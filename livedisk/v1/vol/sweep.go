package vol

import (
	"encoding/json"
	"fmt"
	"log"
	"path"
	"time"
)

// 卷挂着时的自动回收。每次提交都会留下上一代的旧块，不清就一直涨（2026-12 曾攒到 45 GB，在用的只有 49 MB）。
//
// 和 ldctl gc 的规矩一样：存活集 = 当前代 ∪ 全部检查点，过了宽限才删，manifest 不删。
// 不同的是不用停机，靠三件事保证不误删：
//  1. 删的每一小批都拿着 commitMu：这时没有提交在进行，v.man 就是真正的当前代。
//  2. 删之前先在 inflight 里占住这个哈希，并从 known 里去掉。同样的内容正好又被写出来时，
//     上传的人会等删完，再自己传一遍，不会以为它还在。
//  3. 每批之前确认 head.json 还是自己写的那一份；被别人动过就停手。
const (
	sweepFirst = 10 * time.Minute // 刚挂上先不忙，让开机时的读写过去
	sweepEvery = 24 * time.Hour
	SweepGrace = 24 * time.Hour
	sweepBatch = 20 // 一批删多少块；批与批之间放开锁，不挡着写入
)

// StartSweeping 在后台每天回收一次，直到卷关闭。失败只记日志，下次再来，不影响读写。
func (v *Volume) StartSweeping() {
	go func() {
		t := time.NewTimer(sweepFirst)
		defer t.Stop()
		for {
			select {
			case <-v.stop:
				return
			case <-t.C:
			}
			n, size, err := v.Sweep(SweepGrace)
			log.Printf("SWEEP 删掉没人用的旧块=%d 回收=%d 字节 err=%v", n, size, err)
			t.Reset(sweepEvery)
		}
	}()
}

// Sweep 回收一次，返回删掉的块数和字节数。
func (v *Volume) Sweep(grace time.Duration) (n int, size int64, err error) {
	pinned, err := v.s.checkpointBlocks()
	if err != nil {
		return 0, 0, err
	}
	objs, err := v.s.listObjects("blocks/")
	if err != nil {
		return 0, 0, err
	}
	var old []objInfo
	for _, o := range objs {
		if !pinned[path.Base(o.Key)] && time.Since(o.LastModified) >= grace {
			old = append(old, o)
		}
	}
	for len(old) > 0 {
		batch := old[:min(sweepBatch, len(old))]
		old = old[len(batch):]
		dn, ds, err := v.sweepBatch(batch)
		n, size = n+dn, size+ds
		if err != nil {
			return n, size, err
		}
		select {
		case <-v.stop:
			return n, size, nil
		default:
		}
	}
	return n, size, nil
}

func (v *Volume) sweepBatch(batch []objInfo) (n int, size int64, err error) {
	v.commitMu.Lock()
	defer v.commitMu.Unlock()
	if err := v.check(); err != nil {
		return 0, 0, err
	}
	live := make(map[string]bool, len(v.man.Blocks))
	for _, b := range v.man.Blocks {
		live[b[len("sha256:"):]] = true
	}
	checked := false
	for _, o := range batch {
		sum := path.Base(o.Key)
		if live[sum] {
			continue
		}
		if !checked { // 这一批真有要删的才去问
			if _, etag, err := v.s.readHead(); err != nil {
				return n, size, err
			} else if etag != v.headETag {
				return n, size, fmt.Errorf("head 被别人动过，不再删")
			}
			checked = true
		}
		if !v.claimDelete(sum) {
			continue // 正有人在传同样的内容，留着
		}
		err := v.s.delete(o.Key)
		v.endPut(sum, false)
		if err != nil {
			return n, size, err
		}
		n, size = n+1, size+o.Size
	}
	return n, size, nil
}

// claimDelete 占住一个哈希准备删。返回 false 表示它正在上传。占住后要调 endPut(sum, false)。
func (v *Volume) claimDelete(sum string) bool {
	v.mu.Lock()
	defer v.mu.Unlock()
	if _, busy := v.inflight[sum]; busy {
		return false
	}
	delete(v.known, sum)
	v.inflight[sum] = make(chan struct{})
	return true
}

// checkpointBlocks 返回全部检查点引用到的块。
func (s *Store) checkpointBlocks() (map[string]bool, error) {
	keys, err := s.listAfter("checkpoints/", "")
	if err != nil {
		return nil, err
	}
	out := map[string]bool{}
	for _, k := range keys {
		o, err := s.get(k)
		if err != nil {
			return nil, err
		}
		var c Checkpoint
		if err := json.Unmarshal(o.Body, &c); err != nil {
			return nil, fmt.Errorf("检查点 %s 解析失败: %w", k, err)
		}
		m, _, err := s.readManifest(c.Generation, "")
		if err != nil {
			return nil, fmt.Errorf("检查点 %s: %w", k, err)
		}
		for _, b := range m.Blocks {
			out[b[len("sha256:"):]] = true
		}
	}
	return out, nil
}
