package vol

import (
	"strings"
	"testing"
	"time"
)

// 卷挂着时回收：只删没人用的，检查点和当前代都在，删过的内容再写回来也不丢。
func TestSweepWhileMounted(t *testing.T) {
	f, s := setup(t)
	v := open(t, s, t.TempDir())
	a, b, c := random(BlockSize), random(BlockSize), random(BlockSize)
	must(t, v.WriteAt(a, 0))
	must(t, v.Flush())
	if _, err := CreateCheckpoint(s, "keep", ""); err != nil {
		t.Fatal(err)
	}
	for _, x := range [][]byte{b, c} { // A 只剩检查点在用，B 没人用，C 是当前代
		must(t, v.WriteAt(x, 0))
		must(t, v.Flush())
	}
	if n, _, err := v.Sweep(24 * time.Hour); err != nil || n != 0 {
		t.Fatalf("宽限内不该删: %d %v", n, err)
	}
	n, size, err := v.Sweep(0)
	must(t, err)
	objs := blockObjs(f)
	if n != 1 || size != BlockSize || !objs[blockKey(sha(a))] || objs[blockKey(sha(b))] || !objs[blockKey(sha(c))] {
		t.Fatalf("删错了: n=%d %v", n, objs)
	}
	// 被删的 B 又写回来：必须真的重传，不能以为它还在
	must(t, v.WriteAt(b, 0))
	must(t, v.Flush())
	if !blockObjs(f)[blockKey(sha(b))] {
		t.Fatal("写回删过的内容，却没有重传")
	}
	must(t, v.Close())
	v = open(t, s, t.TempDir()) // 空缓存，逼它从 R2 读
	expect(t, v, 0, b)
	must(t, v.Close())
}

// 正在上传的哈希不删；head 被别人动过就停手。
func TestSweepStandsBack(t *testing.T) {
	f, s := setup(t)
	v := open(t, s, t.TempDir())
	a, b := random(BlockSize), random(BlockSize)
	for _, x := range [][]byte{a, b} {
		must(t, v.WriteAt(x, 0))
		must(t, v.Flush())
	}
	v.mu.Lock()
	v.inflight[sha(a)] = make(chan struct{})
	v.mu.Unlock()
	if n, _, err := v.Sweep(0); err != nil || n != 0 {
		t.Fatalf("有人在传同样的内容，不该删: %d %v", n, err)
	}
	v.endPut(sha(a), false)
	f.mu.Lock()
	f.objs["head.json"] = append(f.objs["head.json"], ' ')
	f.mu.Unlock()
	if n, _, err := v.Sweep(0); n != 0 || err == nil || !strings.Contains(err.Error(), "head") {
		t.Fatalf("head 变了还在删: %d %v", n, err)
	}
	if !blockObjs(f)[blockKey(sha(a))] {
		t.Fatal("不该删")
	}
}

// 一边不停写、一边回收：最后读回来必须对。用 -race 跑。
func TestSweepDuringWrites(t *testing.T) {
	_, s := setup(t)
	v := open(t, s, t.TempDir())
	pool := [][]byte{random(BlockSize), random(BlockSize), random(BlockSize)} // 反复写同几份内容，专撞「删了又要用」
	done := make(chan error, 1)
	go func() {
		for range 60 {
			if _, _, err := v.Sweep(0); err != nil {
				done <- err
				return
			}
		}
		done <- nil
	}()
	var last [2][]byte
	for i := range 8 {
		for n := range last {
			last[n] = pool[(i+n)%len(pool)]
			must(t, v.WriteAt(last[n], int64(n)*BlockSize))
		}
		must(t, v.Flush())
	}
	must(t, <-done)
	must(t, v.Close())
	v = open(t, s, t.TempDir())
	for n := range last {
		expect(t, v, int64(n)*BlockSize, last[n])
	}
	must(t, v.Close())
}
