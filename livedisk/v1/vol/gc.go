package vol

import (
	"encoding/json"
	"errors"
	"fmt"
	"path"
	"time"
)

// GCReport 是一次回收的账。Deleted 只数真的删掉的；dry-run 时 WouldDelete 是本应删的数量。
type GCReport struct {
	HeadGeneration int64
	TotalBlocks    int   // 桶里 blocks/ 下的对象总数
	LiveBlocks     int   // head 当前代 ∪ 全部检查点引用到的不同块数
	Candidates     int   // 没人引用的块数
	KeptByGrace    int   // 候选里因宽限未到而保留的
	WouldDelete    int   // dry-run 时本应删的
	Deleted        int   // 实际删掉的
	BytesReclaimed int64 // 实际删掉的字节数
}

// GC mark-and-sweep 回收没人引用的块对象。
//
// 安全边界，三条：
//  1. 必须独占租约：调用方给出卷的缓存目录，这里自己去拿租约——卷还挂着
//     （租约新鲜或同目录被占）就直接被拒。GC 永远在停机状态下跑。
//  2. 存活集 = head 当前代 + 全部检查点的 manifest，三者之外的块才算候选。
//     manifest 本身和检查点记录永不删（那是历史账，删了回滚就无从谈起）。
//  3. 真删之前再读一次 head：世代或 ETag 变了就一个都不删。宽限按对象的
//     LastModified 算（服务端时间），防的是「块刚传上去、manifest 还没提交」
//     这种半途状态被误收——那种块在宽限内永远保留。
func GC(s *Store, cacheDir string, grace time.Duration, dryRun bool) (rep *GCReport, err error) {
	l, err := acquireLease(s, cacheDir)
	if err != nil {
		return nil, err
	}
	defer func() { err = errors.Join(err, l.release()) }()

	// GC 可能跑得比租约新鲜期久，期间自己续约；续约失败就中止。
	beatErr := make(chan error, 1)
	stopBeat := make(chan struct{})
	defer close(stopBeat)
	go func() {
		t := time.NewTicker(heartbeatEvery)
		defer t.Stop()
		for {
			select {
			case <-stopBeat:
				return
			case <-t.C:
				if err := l.beat(); err != nil {
					select {
					case beatErr <- err:
					default:
					}
					return
				}
			}
		}
	}()

	h, hetag, err := s.readHead()
	if err != nil {
		return nil, err
	}
	live := map[string]bool{}
	mark := func(gen int64, etag string) error {
		m, _, err := s.readManifest(gen, etag)
		if err != nil {
			return err
		}
		for _, v := range m.Blocks {
			live[v[len("sha256:"):]] = true
		}
		return nil
	}
	if err := mark(h.Generation, h.ManifestETag); err != nil {
		return nil, err
	}
	ckKeys, err := s.listAfter("checkpoints/", "")
	if err != nil {
		return nil, err
	}
	for _, k := range ckKeys {
		o, err := s.get(k)
		if err != nil {
			return nil, err
		}
		var c Checkpoint
		if err := json.Unmarshal(o.Body, &c); err != nil {
			return nil, fmt.Errorf("检查点 %s 解析失败: %w", k, err)
		}
		if err := mark(c.Generation, ""); err != nil {
			return nil, fmt.Errorf("检查点 %s: %w", k, err)
		}
	}

	objs, err := s.listObjects("blocks/")
	if err != nil {
		return nil, err
	}
	rep = &GCReport{HeadGeneration: h.Generation, TotalBlocks: len(objs), LiveBlocks: len(live)}
	nowT := time.Now()
	var del []objInfo
	for _, o := range objs {
		if live[path.Base(o.Key)] {
			continue
		}
		rep.Candidates++
		if nowT.Sub(o.LastModified) < grace {
			rep.KeptByGrace++
			continue
		}
		del = append(del, o)
	}
	if len(del) == 0 {
		return rep, nil
	}
	if dryRun {
		rep.WouldDelete = len(del)
		return rep, nil
	}
	select {
	case err := <-beatErr:
		return nil, fmt.Errorf("GC 中止：租约续约失败: %w", err)
	default:
	}
	// 删之前最后一道闸：head 必须还是标记时的那一代、那个 ETag。
	h2, hetag2, err := s.readHead()
	if err != nil {
		return nil, err
	}
	if h2.Generation != h.Generation || hetag2 != hetag {
		return nil, fmt.Errorf("GC 中止：head 已从 generation %d（ETag %s）变为 %d（ETag %s），一个都不删",
			h.Generation, hetag, h2.Generation, hetag2)
	}
	for _, o := range del {
		if err := s.delete(o.Key); err != nil {
			return rep, err
		}
		rep.Deleted++
		rep.BytesReclaimed += o.Size
	}
	return rep, nil
}
