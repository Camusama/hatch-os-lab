package vol

import (
	"bytes"
	"crypto/rand"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

// fakeR2 是内存版 S3：只有 GET / 条件 PUT / LIST，外加一个故障钩子。
type fakeR2 struct {
	mu    sync.Mutex
	objs  map[string][]byte
	mtime map[string]time.Time
	log   []string
	// before 返回非 0 就直接以该状态码失败；after 为真时写入已生效但应答丢失（回 500）
	before func(method, key string) int
	after  func(method, key string) bool
}

func (f *fakeR2) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	body, _ := io.ReadAll(r.Body)
	key := strings.TrimPrefix(r.URL.Path, "/b/vol/t/")
	xmlErr := func(code int, name string) {
		w.WriteHeader(code)
		fmt.Fprintf(w, "<Error><Code>%s</Code></Error>", name)
	}
	if f.before != nil {
		if c := f.before(r.Method, key); c != 0 {
			xmlErr(c, "Injected")
			return
		}
	}
	old, exists := f.objs[key]
	etag := func(b []byte) string { return `"` + md5hex(b) + `"` }
	switch {
	case r.URL.Query().Get("list-type") == "2":
		q := r.URL.Query()
		fmt.Fprint(w, "<ListBucketResult>")
		var ks []string
		for k := range f.objs {
			if full := "vol/t/" + k; strings.HasPrefix(full, q.Get("prefix")) && full > q.Get("start-after") {
				ks = append(ks, full)
			}
		}
		for i := range ks {
			for j := i + 1; j < len(ks); j++ {
				if ks[j] < ks[i] {
					ks[i], ks[j] = ks[j], ks[i]
				}
			}
			rel := strings.TrimPrefix(ks[i], "vol/t/")
			fmt.Fprintf(w, "<Contents><Key>%s</Key><LastModified>%s</LastModified><Size>%d</Size></Contents>",
				ks[i], f.mtime[rel].UTC().Format("2006-01-02T15:04:05.000Z"), len(f.objs[rel]))
		}
		fmt.Fprint(w, "</ListBucketResult>")
	case r.Method == "DELETE":
		delete(f.objs, key)
		delete(f.mtime, key)
		w.WriteHeader(http.StatusNoContent)
	case r.Method == "GET" && !exists:
		xmlErr(404, "NoSuchKey")
	case r.Method == "GET":
		w.Header().Set("ETag", etag(old))
		w.Header().Set("Last-Modified", f.mtime[key].UTC().Format(http.TimeFormat))
		w.Write(old)
	case r.Method == "PUT":
		im, inm := r.Header.Get("If-Match"), r.Header.Get("If-None-Match")
		if im == "" && inm == "" {
			xmlErr(400, "UnconditionalPut")
			return
		}
		if (inm == "*" && exists) || (im != "" && (!exists || im != etag(old))) {
			xmlErr(412, "PreconditionFailed")
			return
		}
		f.objs[key], f.mtime[key] = body, time.Now()
		f.log = append(f.log, key)
		if f.after != nil && f.after(r.Method, key) {
			xmlErr(500, "ResponseLost")
			return
		}
		w.Header().Set("ETag", etag(body))
	}
}

func setup(t *testing.T) (*fakeR2, *Store) {
	t.Helper()
	f := &fakeR2{objs: map[string][]byte{}, mtime: map[string]time.Time{}}
	srv := httptest.NewServer(f)
	t.Cleanup(srv.Close)
	for k, v := range map[string]string{"R2_ENDPOINT": srv.URL, "R2_BUCKET": "b", "R2_ACCESS_KEY_ID": "x", "R2_SECRET_ACCESS_KEY": "y"} {
		t.Setenv(k, v)
	}
	s, err := NewStore("t")
	if err != nil {
		t.Fatal(err)
	}
	if err := Init(s, "t", 8*BlockSize); err != nil {
		t.Fatal(err)
	}
	return f, s
}

func must(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func open(t *testing.T, s *Store, dir string) *Volume {
	t.Helper()
	v, err := Open(s, "t", dir, nil)
	must(t, err)
	return v
}

func random(n int) []byte { b := make([]byte, n); rand.Read(b); return b }

func expect(t *testing.T, v *Volume, off int64, want []byte) {
	t.Helper()
	got := make([]byte, len(want))
	must(t, v.ReadAt(got, off))
	if !bytes.Equal(got, want) {
		t.Fatalf("offset %d 内容不符", off)
	}
}

func TestRoundTripAndOrder(t *testing.T) {
	f, s := setup(t)
	v := open(t, s, t.TempDir())
	data := random(3*BlockSize + 777) // 跨块、两端不对齐
	must(t, v.WriteAt(data, BlockSize-500))
	f.mu.Lock()
	f.log = nil
	f.mu.Unlock()
	must(t, v.Flush())
	n := len(f.log)
	if f.log[n-1] != "head.json" || f.log[n-2] != manifestKey(1) {
		t.Fatalf("提交顺序不对: %v", f.log)
	}
	for _, k := range f.log[:n-2] {
		if !strings.HasPrefix(k, "blocks/") {
			t.Fatalf("manifest 之前写了非块对象: %v", f.log)
		}
	}
	must(t, v.Zero(BlockSize, BlockSize)) // 整块清零 → manifest 里消失
	must(t, v.Close())

	v = open(t, s, t.TempDir()) // 全新缓存
	copy(data[500:], make([]byte, BlockSize))
	expect(t, v, BlockSize-500, data)
	if _, ok := v.man.Blocks["1"]; ok {
		t.Fatal("清零的块仍在 manifest 里")
	}
	must(t, v.Close())
}

// 在提交的每一步注入失败：flush 必须报错并停写，重开后必须是旧的一代。
func TestFailStopAtEveryStep(t *testing.T) {
	for _, step := range []string{"blocks/", "manifests/", "head.json"} {
		t.Run(step, func(t *testing.T) {
			f, s := setup(t)
			dir := t.TempDir()
			v := open(t, s, dir)
			old, neu := random(BlockSize), random(BlockSize)
			must(t, v.WriteAt(old, 0))
			must(t, v.Flush())
			must(t, v.WriteAt(neu, 0))
			f.mu.Lock()
			f.before = func(m, k string) int {
				if m == "PUT" && strings.HasPrefix(k, step) {
					return 403
				}
				return 0
			}
			f.mu.Unlock()
			if err := v.Flush(); !errors.Is(err, ErrStopped) {
				t.Fatalf("flush 应失败停写，得到 %v", err)
			}
			if v.WriteAt(neu, 0) == nil || v.ReadAt(neu[:1], 0) == nil || v.Flush() == nil {
				t.Fatal("停写后仍在服务")
			}
			f.mu.Lock()
			f.before = nil
			f.mu.Unlock()
			v.lease.lock.Close() // 模拟进程死亡
			v = open(t, s, dir)
			expect(t, v, 0, old)
			must(t, v.WriteAt(neu, 0)) // 有孤儿 manifest 时也要能继续提交
			must(t, v.Close())
			v = open(t, s, t.TempDir())
			expect(t, v, 0, neu)
			must(t, v.Close())
		})
	}
}

// head PUT 已生效但应答丢失：重试会吃 412，必须认出是自己写成的。
func TestLostHeadResponse(t *testing.T) {
	f, s := setup(t)
	v := open(t, s, t.TempDir())
	must(t, v.WriteAt(random(BlockSize), 0))
	lost := false
	f.mu.Lock()
	f.after = func(_, k string) bool {
		if k == "head.json" && !lost {
			lost = true
			return true
		}
		return false
	}
	f.mu.Unlock()
	must(t, v.Flush())
	must(t, v.Close())
}

func TestForeignHeadChangeStopsWriter(t *testing.T) {
	f, s := setup(t)
	v := open(t, s, t.TempDir())
	must(t, v.WriteAt(random(10), 0))
	f.mu.Lock()
	f.objs["head.json"] = append(f.objs["head.json"], ' ')
	f.mu.Unlock()
	if err := v.Flush(); !errors.Is(err, ErrPrecondition) || !errors.Is(err, ErrStopped) {
		t.Fatalf("得到 %v", err)
	}
}

func TestCorruptBlockNeverServed(t *testing.T) {
	f, s := setup(t)
	v := open(t, s, t.TempDir())
	must(t, v.WriteAt(random(BlockSize), 0))
	must(t, v.Close())
	f.mu.Lock()
	for k, b := range f.objs {
		if strings.HasPrefix(k, "blocks/") {
			b[12345] ^= 1
		}
	}
	f.mu.Unlock()
	v = open(t, s, t.TempDir())
	if err := v.ReadAt(make([]byte, 10), 0); !errors.Is(err, ErrStopped) {
		t.Fatalf("坏块没有触发停写: %v", err)
	}
}

func TestLease(t *testing.T) {
	f, s := setup(t)
	dir := t.TempDir()
	v := open(t, s, dir)
	if _, err := Open(s, "t", t.TempDir(), nil); err == nil || !strings.Contains(err.Error(), "拒绝") {
		t.Fatalf("新鲜租约下第二份应被拒: %v", err)
	}
	if _, err := Open(s, "t", dir, nil); err == nil || !strings.Contains(err.Error(), "拒绝") {
		t.Fatalf("同一缓存目录的第二份应被拒: %v", err)
	}
	v.lease.lock.Close() // 进程死亡，租约没释放
	v = open(t, s, dir)  // 自己可以马上回来
	f.mu.Lock()
	f.mtime["lease.json"] = time.Now().Add(-2 * time.Minute)
	f.mu.Unlock()
	v2 := open(t, s, t.TempDir()) // 过期可接手
	if err := v.lease.beat(); !errors.Is(err, ErrPrecondition) {
		t.Fatalf("旧主人心跳应 412: %v", err)
	}
	must(t, v2.Close())
}

// 断一会儿网不该停写；租约真被别人接手了才停。
func TestHeartbeatSurvivesOutage(t *testing.T) {
	f, s := setup(t)
	v := open(t, s, t.TempDir())
	data := random(100)
	must(t, v.WriteAt(data, 0))
	f.mu.Lock()
	f.before = func(_, key string) int {
		if key == "lease.json" {
			return 403 // 不重试的失败，测试不用等退避
		}
		return 0
	}
	f.mu.Unlock()
	err := v.lease.beat()
	if err == nil || !v.keepLease(err) {
		t.Fatalf("断网时不该停写: %v", err)
	}
	expect(t, v, 0, data)
	must(t, v.Flush())
	f.mu.Lock()
	f.before = nil
	f.mu.Unlock()
	must(t, v.lease.beat()) // 网络回来，接着续
	f.mu.Lock()
	f.mtime["lease.json"] = time.Now().Add(-2 * time.Minute)
	f.mu.Unlock()
	v2 := open(t, s, t.TempDir())
	if v.keepLease(v.lease.beat()) || !errors.Is(v.Flush(), ErrStopped) {
		t.Fatal("租约被接手后必须停写")
	}
	must(t, v2.Close())
}

func TestCheckpointRollback(t *testing.T) {
	_, s := setup(t)
	dir := t.TempDir()
	v := open(t, s, dir)
	a, b := random(2*BlockSize), random(2*BlockSize)
	must(t, v.WriteAt(a, 0))
	must(t, v.Flush())
	_, err := CreateCheckpoint(s, "c1", "")
	must(t, err)
	if _, err := CreateCheckpoint(s, "c1", "再来"); !errors.Is(err, ErrPrecondition) {
		t.Fatalf("检查点不可覆盖: %v", err)
	}
	must(t, v.WriteAt(b, 0))
	must(t, v.Flush())
	if _, _, err := Rollback(s, "c1", dir); err == nil {
		t.Fatal("守护进程还在时不该能回滚")
	}
	must(t, v.Close())
	_, _, err = Rollback(s, "c1", dir)
	must(t, err)
	v = open(t, s, dir) // 缓存里是 b，哈希对不上，必须回源
	expect(t, v, 0, a)
	must(t, v.WriteAt(b, 0))
	must(t, v.Flush()) // 新一代不能撞上被回滚掉的 manifest
	if v.head.Generation != 3 || *v.head.PrevGeneration != 1 {
		t.Fatalf("head=%+v", v.head)
	}
	must(t, v.Close())
}

func TestConcurrentFlushesMerge(t *testing.T) {
	_, s := setup(t)
	v := open(t, s, t.TempDir())
	var wg sync.WaitGroup
	data := random(40 * 4096)
	for i := range 40 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if err := v.WriteAt(data[i*4096:(i+1)*4096], int64(i*4096)); err != nil {
				t.Error(err)
			}
			if err := v.Flush(); err != nil {
				t.Error(err)
			}
		}()
	}
	wg.Wait()
	expect(t, v, 0, data)
	if g := v.head.Generation; g > 5 {
		t.Fatalf("40 个并发 flush 产生了 %d 代，没有合并", g)
	}
	must(t, v.Close())
}

func blockObjs(f *fakeR2) map[string]bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	out := map[string]bool{}
	for k := range f.objs {
		if strings.HasPrefix(k, "blocks/") {
			out[k] = true
		}
	}
	return out
}

// 后台预传：写完不 flush，块也应该自己先到 R2；head 在 flush 前不许动。
func TestBackgroundUploadPrecedesFlush(t *testing.T) {
	f, s := setup(t)
	v := open(t, s, t.TempDir())
	data := random(BlockSize)
	must(t, v.WriteAt(data, 0))
	key := blockKey(sha(data))
	deadline := time.Now().Add(15 * time.Second)
	for !blockObjs(f)[key] {
		if time.Now().After(deadline) {
			t.Fatal("写后 15 秒内后台没把块传上去")
		}
		time.Sleep(20 * time.Millisecond)
	}
	if g := v.head.Generation; g != 0 {
		t.Fatalf("还没 flush，head 不该动，generation=%d", g)
	}
	must(t, v.Flush())
	if g := v.head.Generation; g != 1 {
		t.Fatalf("flush 后 generation=%d，应为 1", g)
	}
	must(t, v.Close())
}

// GC：存活 = head 当前代 ∪ 检查点；宽限内不删、dry-run 不删、真删只删孤儿。
func TestGC(t *testing.T) {
	f, s := setup(t)
	dir := t.TempDir()
	v := open(t, s, dir)
	a, b, c := random(BlockSize), random(BlockSize), random(BlockSize)
	must(t, v.WriteAt(a, 0))
	must(t, v.Flush()) // gen1: {0:A}
	if _, err := CreateCheckpoint(s, "keep", ""); err != nil {
		t.Fatal(err)
	}
	must(t, v.WriteAt(b, BlockSize))
	must(t, v.Flush()) // gen2: {0:A, 1:B}
	must(t, v.WriteAt(c, BlockSize))
	must(t, v.Flush()) // gen3: {0:A, 1:C}，B 成孤儿
	must(t, v.Close())

	rep, err := GC(s, dir, 24*time.Hour, false)
	must(t, err)
	if rep.Deleted != 0 || rep.Candidates != 1 || rep.KeptByGrace != 1 {
		t.Fatalf("宽限内不该删: %+v", rep)
	}
	if n := len(blockObjs(f)); n != 3 {
		t.Fatalf("块数应为 3，实际 %d", n)
	}

	rep, err = GC(s, dir, 0, true)
	must(t, err)
	if rep.WouldDelete != 1 || rep.Deleted != 0 {
		t.Fatalf("dry-run 不对: %+v", rep)
	}
	if n := len(blockObjs(f)); n != 3 {
		t.Fatalf("dry-run 后块数应为 3，实际 %d", n)
	}

	rep, err = GC(s, dir, 0, false)
	must(t, err)
	if rep.Deleted != 1 || rep.LiveBlocks != 2 {
		t.Fatalf("GC 结果不对: %+v", rep)
	}
	objs := blockObjs(f)
	if !objs[blockKey(sha(a))] || !objs[blockKey(sha(c))] || objs[blockKey(sha(b))] {
		t.Fatalf("删错了块: %v", objs)
	}

	// GC 后检查点回滚仍可用
	if _, _, err := Rollback(s, "keep", dir); err != nil {
		t.Fatal(err)
	}
	v = open(t, s, dir)
	expect(t, v, 0, a)
	must(t, v.Close())
}
