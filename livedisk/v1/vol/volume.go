package vol

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"strconv"
	"sync"
	"time"
)

const (
	headSpacing   = 1100 * time.Millisecond // R2 同一个键每秒最多写 1 次
	uploadWorkers = 8
	bgWorkers     = 4 // 后台预传脏块的并发
)

var ErrStopped = errors.New("活盘已停写（fail-stop）")

var zeroBlock = make([]byte, BlockSize)

// block 是一块的本地状态。三种情形：zero = 全零；present = 缓存文件里的内容可信；
// 都不是 = 内容是 R2 上的 base，用到时再取。
type block struct {
	mu      sync.Mutex
	base    string // 打开时 manifest 里的哈希（hex），空 = 未分配
	present bool
	zero    bool
}

type Volume struct {
	s      *Store
	name   string
	size   int64
	id     string // 本次打开的唯一标识，写进 manifest 的 created_by
	cache  *os.File
	lease  *heldLease
	blocks []block
	stop   chan struct{}
	hbDone chan struct{}
	onFail func()

	mu       sync.Mutex // 保护下面四项
	failed   error
	dirty    map[int]struct{}
	writeSeq uint64 // 每个写完成 +1
	flushes  uint64

	// 后台预传：写完的块先异步传上 R2，flush 时大半已经在上面了。
	// 它只影响速度，不影响语义：flush 仍以「当前内容哈希已在 R2」为准，
	// 预传没赶上的块由 commit 自己同步补传（见 uploadDirty）。
	bgq      chan int
	bgStop   chan struct{}
	bgDone   chan struct{}
	bgInQ    map[int]bool            // 已在预传队列里，由 mu 保护
	inflight map[string]chan struct{} // 正在 PUT 的块哈希 → 完成时关闭，由 mu 保护

	commitMu     sync.Mutex // 同一时刻只有一个提交；下面几项只在持有它时读写
	committedSeq uint64     // 已进入某一代的写序号
	man          *Manifest
	head         Head
	headETag     string
	nextGen      int64
	lastHeadCAS  time.Time
	known        map[string]bool // 已确认在 R2 上的块
}

// Open 拿租约、读 head → manifest，并准备本地缓存。onFail 在 fail-stop 时调用一次（插件用它退出进程）。
func Open(s *Store, volID, cacheDir string, onFail func()) (v *Volume, err error) {
	l, err := acquireLease(s, cacheDir)
	if err != nil {
		return nil, err
	}
	defer func() {
		if err != nil {
			err = errors.Join(err, l.release())
		}
	}()
	h, hetag, err := s.readHead()
	if err != nil {
		return nil, err
	}
	m, _, err := s.readManifest(h.Generation, h.ManifestETag)
	if err != nil {
		return nil, err
	}
	if m.Volume != volID {
		return nil, fmt.Errorf("manifest 属于卷 %q，不是 %q", m.Volume, volID)
	}
	// head 之后可能还有 manifest：崩在「写完 manifest、没拨 head」之间，或回滚过。
	// manifest 不可变，所以新一代要排在所有已存在的之后。
	next := h.Generation + 1
	later, err := s.listAfter("manifests/", manifestKey(h.Generation))
	if err != nil {
		return nil, err
	}
	if len(later) > 0 {
		var last int64
		if _, err := fmt.Sscanf(later[len(later)-1], "manifests/%d.json", &last); err != nil {
			return nil, fmt.Errorf("无法解析 %s: %w", later[len(later)-1], err)
		}
		next = last + 1
	}
	f, err := os.OpenFile(filepath.Join(cacheDir, "cache.img"), os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		return nil, err
	}
	if err := f.Truncate(m.VolumeBytes); err != nil {
		f.Close()
		return nil, err
	}
	v = &Volume{s: s, name: volID, size: m.VolumeBytes, id: hostname() + "/" + strconv.Itoa(os.Getpid()) + "/" + randomID(),
		cache: f, lease: l, blocks: make([]block, m.VolumeBytes/BlockSize), stop: make(chan struct{}),
		hbDone: make(chan struct{}), onFail: onFail, dirty: map[int]struct{}{},
		man: m, head: *h, headETag: hetag, nextGen: next, lastHeadCAS: time.Now(), known: map[string]bool{},
		bgq: make(chan int, 1024), bgStop: make(chan struct{}), bgDone: make(chan struct{}), bgInQ: map[int]bool{},
		inflight: map[string]chan struct{}{}}
	for i := range v.blocks {
		if sum := m.Blocks[strconv.Itoa(i)]; sum != "" {
			v.blocks[i].base = sum[len("sha256:"):]
			v.known[v.blocks[i].base] = true
		} else {
			v.blocks[i].zero = true
		}
	}
	go v.heartbeat()
	v.startBG()
	log.Printf("OPEN 卷=%s generation=%d 已分配块=%d 下一代=%d 租约=%s", volID, h.Generation, len(m.Blocks), next, l.l.Owner)
	return v, nil
}

func (v *Volume) Size() int64 { return v.size }

func (v *Volume) heartbeat() {
	defer close(v.hbDone)
	t := time.NewTicker(heartbeatEvery)
	defer t.Stop()
	for {
		select {
		case <-v.stop:
			return
		case <-t.C:
			if !v.keepLease(v.lease.beat()) {
				return
			}
		}
	}
}

// keepLease 处理一次心跳的结果，返回还要不要继续。
// 只有「租约被别人动过」才停写。断网时继续服务、下一拍再试：万一这期间有别的主人接手，
// 恢复后的第一次心跳会 412，提交也过不了 head.json 的 CAS，不会写坏数据。
func (v *Volume) keepLease(err error) bool {
	if errors.Is(err, ErrPrecondition) {
		v.fail(fmt.Errorf("租约心跳失败: %w", err))
		return false
	}
	if err != nil {
		log.Printf("租约心跳没送到，%v 后再试: %v", heartbeatEvery, err)
	}
	return true
}

// fail 让卷永久停写：之后一切读写都返回错误，然后 onFail 退出进程。
func (v *Volume) fail(err error) error {
	v.mu.Lock()
	first := v.failed == nil
	if first {
		v.failed = err
	}
	v.mu.Unlock()
	if first {
		log.Printf("FATAL 停写: %v", err)
		if v.onFail != nil {
			v.onFail()
		}
	}
	return fmt.Errorf("%w: %w", ErrStopped, err)
}

func (v *Volume) check() error {
	v.mu.Lock()
	defer v.mu.Unlock()
	if v.failed != nil {
		return fmt.Errorf("%w: %w", ErrStopped, v.failed)
	}
	return nil
}

func sha(b []byte) string { h := sha256.Sum256(b); return hex.EncodeToString(h[:]) }

// ensure 让第 n 块的内容在缓存文件里可信（调用方持有 b.mu）。
// 缓存里的旧内容哈希对得上 manifest 才用，否则回源；回源内容也必须对上，否则 fail-stop。
func (v *Volume) ensure(n int, b *block) error {
	if b.present {
		return nil
	}
	off := int64(n) * BlockSize
	if b.zero {
		if _, err := v.cache.WriteAt(zeroBlock, off); err != nil {
			return v.fail(err)
		}
		b.present, b.zero = true, false
		return nil
	}
	buf := make([]byte, BlockSize)
	if _, err := v.cache.ReadAt(buf, off); err != nil {
		return v.fail(err)
	}
	if sha(buf) == b.base {
		b.present = true
		log.Printf("CACHE block=%d 旧缓存哈希吻合，复用", n)
		return nil
	}
	t0 := time.Now()
	o, err := v.s.get(blockKey(b.base))
	if err != nil {
		return v.fail(fmt.Errorf("读块 %d: %w", n, err))
	}
	if got := sha(o.Body); len(o.Body) != BlockSize || got != b.base {
		return v.fail(fmt.Errorf("块 %d 校验失败：期望 sha256 %s，R2 给的是 %s（%d 字节）", n, b.base, got, len(o.Body)))
	}
	if _, err := v.cache.WriteAt(o.Body, off); err != nil {
		return v.fail(err)
	}
	b.present = true
	log.Printf("GET block=%d %dms sha256 ok", n, time.Since(t0).Milliseconds())
	return nil
}

// each 把 [off, off+n) 切成逐块的片段。
func (v *Volume) each(off, n int64, f func(idx int, in, pos, ln int64) error) error {
	if off < 0 || n < 0 || off+n > v.size {
		return fmt.Errorf("越界访问 offset=%d count=%d", off, n)
	}
	for pos := int64(0); pos < n; {
		in := (off + pos) % BlockSize
		ln := min(BlockSize-in, n-pos)
		if err := f(int((off+pos)/BlockSize), in, pos, ln); err != nil {
			return err
		}
		pos += ln
	}
	return nil
}

func (v *Volume) ReadAt(p []byte, off int64) error {
	if err := v.check(); err != nil {
		return err
	}
	return v.each(off, int64(len(p)), func(n int, in, pos, ln int64) error {
		b := &v.blocks[n]
		b.mu.Lock()
		defer b.mu.Unlock()
		if b.zero {
			clear(p[pos : pos+ln])
			return nil
		}
		if err := v.ensure(n, b); err != nil {
			return err
		}
		if _, err := v.cache.ReadAt(p[pos:pos+ln], int64(n)*BlockSize+in); err != nil {
			return v.fail(err)
		}
		return nil
	})
}

func (v *Volume) markDirty(n int) {
	v.mu.Lock()
	v.dirty[n] = struct{}{}
	v.writeSeq++
	if !v.bgInQ[n] {
		v.bgInQ[n] = true
		select {
		case v.bgq <- n:
		default: // 队列满就不排了，flush 时同步补传，不阻塞写路径
			delete(v.bgInQ, n)
		}
	}
	v.mu.Unlock()
}

// beginPut 登记一次块上传：known=true 表示已在 R2；mine=true 表示由调用方
// 负责 PUT 并在结束时调 endPut；否则等 done 关闭后回看 known（对方失败就自己传）。
func (v *Volume) beginPut(sum string) (done chan struct{}, mine, known bool) {
	v.mu.Lock()
	defer v.mu.Unlock()
	if v.known[sum] {
		return nil, false, true
	}
	if ch, ok := v.inflight[sum]; ok {
		return ch, false, false
	}
	ch := make(chan struct{})
	v.inflight[sum] = ch
	return ch, true, false
}

func (v *Volume) endPut(sum string, ok bool) {
	v.mu.Lock()
	defer v.mu.Unlock()
	if ok {
		v.known[sum] = true
	}
	if ch, ok2 := v.inflight[sum]; ok2 {
		close(ch)
		delete(v.inflight, sum)
	}
}

func (v *Volume) startBG() {
	var wg sync.WaitGroup
	for range bgWorkers {
		wg.Add(1)
		go func() {
			defer wg.Done()
			v.bgWorker()
		}()
	}
	go func() { wg.Wait(); close(v.bgDone) }()
}

// bgWorker 把脏块的当前快照提前传上 R2。内容寻址，所以传哪一版快照都安全：
// flush 时按当前内容再算哈希，已在 R2 的就跳过 PUT，没赶上的同步补传。
// 预传失败只记日志，绝不停写——真正的失败判定在 flush 的同步路径上。
func (v *Volume) bgWorker() {
	buf := make([]byte, BlockSize)
	for {
		select {
		case <-v.bgStop:
			return
		case n := <-v.bgq:
			v.mu.Lock()
			delete(v.bgInQ, n)
			v.mu.Unlock()
			if v.check() != nil {
				continue
			}
			sum, err := v.snapshotBlock(n, buf)
			if err != nil {
				log.Printf("BG block=%d 快照失败（忽略，flush 会处理）: %v", n, err)
				continue
			}
			if sum == "" {
				continue
			}
			done, mine, known := v.beginPut(sum)
			if known {
				continue
			}
			if !mine { // 同一块已有人在传，等它传完即可
				<-done
				continue
			}
			_, err = v.s.put(blockKey(sum), buf, "")
			v.endPut(sum, err == nil)
			if err != nil {
				log.Printf("BG block=%d 预传失败（flush 时同步重试）: %v", n, err)
				continue
			}
			log.Printf("BG block=%d 预传完成 sha256=%s…", n, sum[:12])
		}
	}
}

func (v *Volume) WriteAt(p []byte, off int64) error {
	if err := v.check(); err != nil {
		return err
	}
	return v.each(off, int64(len(p)), func(n int, in, pos, ln int64) error {
		b := &v.blocks[n]
		b.mu.Lock()
		defer b.mu.Unlock()
		if ln < BlockSize {
			if err := v.ensure(n, b); err != nil {
				return err
			}
		}
		if _, err := v.cache.WriteAt(p[pos:pos+ln], int64(n)*BlockSize+in); err != nil {
			return v.fail(err)
		}
		b.present, b.zero = true, false
		v.markDirty(n)
		return nil
	})
}

// Zero 供 TRIM 与 WRITE_ZEROES 共用：区间读回必为零。整块清零的块会从下一代 manifest 里消失。
func (v *Volume) Zero(off, count int64) error {
	if err := v.check(); err != nil {
		return err
	}
	return v.each(off, count, func(n int, in, pos, ln int64) error {
		b := &v.blocks[n]
		b.mu.Lock()
		defer b.mu.Unlock()
		if b.zero {
			return nil
		}
		if ln == BlockSize {
			b.present, b.zero = false, true
		} else {
			if err := v.ensure(n, b); err != nil {
				return err
			}
			if _, err := v.cache.WriteAt(zeroBlock[:ln], int64(n)*BlockSize+in); err != nil {
				return v.fail(err)
			}
		}
		v.markDirty(n)
		return nil
	})
}

// Flush 返回 nil 当且仅当：调用前已完成的写全部在 R2 上，且 head.json 指向包含它们的一代。
// 排队期间到达的多个 flush 由同一次提交满足。
func (v *Volume) Flush() error {
	v.mu.Lock()
	target := v.writeSeq
	v.flushes++
	v.mu.Unlock()
	v.commitMu.Lock()
	defer v.commitMu.Unlock()
	if err := v.check(); err != nil {
		return err
	}
	if v.committedSeq >= target {
		return nil
	}
	if err := v.commit(); err != nil {
		return v.fail(err)
	}
	return nil
}

// commit 的顺序就是整个设计：块 → manifest → head。任何一步失败都不往下走。
func (v *Volume) commit() error {
	t0 := time.Now()
	v.mu.Lock()
	dirty, seq, flushes := v.dirty, v.writeSeq, v.flushes
	v.dirty = map[int]struct{}{}
	v.mu.Unlock()

	// 1. 脏块全部 PUT 完并核对 ETag
	changed, puts, err := v.uploadDirty(dirty)
	if err != nil {
		return err
	}
	blocks := make(map[string]string, len(v.man.Blocks)+len(changed))
	for k, s := range v.man.Blocks {
		blocks[k] = s
	}
	diff := false
	for n, sum := range changed {
		k, val := strconv.Itoa(n), ""
		if sum != "" {
			val = "sha256:" + sum
		}
		if blocks[k] == val {
			continue
		}
		diff = true
		if val == "" {
			delete(blocks, k)
		} else {
			blocks[k] = val
		}
	}
	if !diff { // 内容与当前代完全相同，当前代已经满足这次 flush
		v.committedSeq = seq
		return nil
	}
	tBlocks := time.Now()

	// 2. 新 manifest，create-only
	parent := v.head.Generation
	m := &Manifest{Version: 1, Volume: v.name, Generation: v.nextGen, Parent: &parent, BlockSize: BlockSize,
		VolumeBytes: v.size, CreatedBy: v.id, CreatedAt: now(), Blocks: blocks, BlocksSHA: canonicalSHA(blocks)}
	metag, err := v.s.put(manifestKey(m.Generation), mustJSON(m), "")
	if err != nil {
		return err
	}

	// 3. CAS 拨 head，两次间隔 ≥1.1 秒
	if d := headSpacing - time.Since(v.lastHeadCAS); d > 0 {
		time.Sleep(d)
	}
	// 等待期间可能已因心跳失败停写，那就绝不能再拨 head
	if err := v.check(); err != nil {
		return err
	}
	h := Head{Generation: m.Generation, ManifestETag: metag, PrevGeneration: &parent}
	hetag, err := v.s.put("head.json", mustJSON(h), v.headETag)
	v.lastHeadCAS = time.Now()
	if err != nil {
		return err
	}
	v.man, v.head, v.headETag, v.nextGen, v.committedSeq = m, h, hetag, m.Generation+1, seq
	log.Printf("COMMIT generation=%d prev=%d 脏块=%d PUT=%d 块上传=%dms 总=%dms 累计flush=%d", m.Generation, parent,
		len(dirty), puts, tBlocks.Sub(t0).Milliseconds(), time.Since(t0).Milliseconds(), flushes)
	return nil
}

// uploadDirty 返回每个脏块的新哈希（空 = 全零）和实际 PUT 次数。
func (v *Volume) uploadDirty(dirty map[int]struct{}) (map[int]string, int, error) {
	jobs := make(chan int, len(dirty))
	for n := range dirty {
		jobs <- n
	}
	close(jobs)
	var (
		mu       sync.Mutex
		wg       sync.WaitGroup
		firstErr error
		puts     int
		out      = make(map[int]string, len(dirty))
	)
	for range min(uploadWorkers, len(dirty)) {
		wg.Add(1)
		go func() {
			defer wg.Done()
			buf := make([]byte, BlockSize)
			for n := range jobs {
				mu.Lock()
				bad := firstErr != nil
				mu.Unlock()
				if bad {
					return
				}
				sum, err := v.snapshotBlock(n, buf)
				if err == nil && sum != "" {
					done, mine, known := v.beginPut(sum)
					switch {
					case known: // 已在 R2
					case mine:
						_, err = v.s.put(blockKey(sum), buf, "")
						v.endPut(sum, err == nil)
						if err == nil {
							mu.Lock()
							puts++
							mu.Unlock()
						}
					default: // 后台正在传同一块：等它，而不是重复 PUT
						<-done
						v.mu.Lock()
						have := v.known[sum]
						v.mu.Unlock()
						if !have { // 后台那次失败了，自己来
							_, err = v.s.put(blockKey(sum), buf, "")
							if err == nil {
								v.mu.Lock()
								v.known[sum] = true
								v.mu.Unlock()
								mu.Lock()
								puts++
								mu.Unlock()
							}
						}
					}
				}
				mu.Lock()
				if err != nil && firstErr == nil {
					firstErr = err
				}
				out[n] = sum
				mu.Unlock()
			}
		}()
	}
	wg.Wait()
	return out, puts, firstErr
}

// snapshotBlock 把第 n 块当前内容拷进 buf 并算哈希。
func (v *Volume) snapshotBlock(n int, buf []byte) (string, error) {
	b := &v.blocks[n]
	b.mu.Lock()
	defer b.mu.Unlock()
	if b.zero {
		return "", nil
	}
	if _, err := v.cache.ReadAt(buf, int64(n)*BlockSize); err != nil {
		return "", err
	}
	if bytes.Equal(buf, zeroBlock) {
		return "", nil
	}
	return sha(buf), nil
}

// Close 正常关闭：最后 flush 一次，停预传，释放租约。
func (v *Volume) Close() error {
	err := v.Flush()
	close(v.bgStop)
	<-v.bgDone
	close(v.stop)
	<-v.hbDone
	if err == nil {
		err = v.lease.release()
	}
	v.cache.Close()
	log.Printf("CLOSE generation=%d err=%v", v.head.Generation, err)
	return err
}
