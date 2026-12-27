package vol

import (
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"sort"
	"strconv"
	"strings"
	"sync"
)

// 离线层（FS 即 State 的直读/直写路径）：不开守护进程、不挂载、不经块设备，
// 直接凭 head/manifest 把卷的块拼成一个本地 ext4 镜像文件，再在镜像上做
// 用户态解析（读）或 debugfs -w 改写（写）。块层纪律不变：写必须先抢租约，
// 且 head 在拼装之后动过就拒绝提交——不许悄悄覆盖在线写者的新世代。

// LoadHead 读 head 指针及其 ETag。
func (s *Store) LoadHead() (*Head, string, error) { return s.readHead() }

// LoadManifest 读并完整校验某一代 manifest。
func (s *Store) LoadManifest(gen int64) (*Manifest, error) {
	m, _, err := s.readManifest(gen, "")
	return m, err
}

// ResolveGeneration 把「世代选择」解析成具体世代号：
// gen >= 0 用 gen；checkpoint 非空用检查点那一代；都空用 head 当前代。
func (s *Store) ResolveGeneration(gen int64, checkpoint string) (int64, error) {
	switch {
	case gen >= 0 && checkpoint != "":
		return 0, fmt.Errorf("--gen 与 --at 不能同时给")
	case checkpoint != "":
		c, err := s.LoadCheckpoint(checkpoint)
		if err != nil {
			return 0, err
		}
		return c.Generation, nil
	case gen >= 0:
		return gen, nil
	default:
		h, _, err := s.readHead()
		if err != nil {
			return 0, err
		}
		return h.Generation, nil
	}
}

// LoadCheckpoint 读一个检查点记录。
func (s *Store) LoadCheckpoint(name string) (*Checkpoint, error) {
	if !nameRe.MatchString(name) {
		return nil, fmt.Errorf("检查点名不合法: %q", name)
	}
	o, err := s.get("checkpoints/" + name + ".json")
	if err != nil {
		return nil, err
	}
	var c Checkpoint
	if err := json.Unmarshal(o.Body, &c); err != nil {
		return nil, err
	}
	return &c, nil
}

// ListCheckpoints 列出全部检查点（按名字排序）。
func (s *Store) ListCheckpoints() ([]Checkpoint, error) {
	keys, err := s.listAfter("checkpoints/", "")
	if err != nil {
		return nil, err
	}
	out := make([]Checkpoint, 0, len(keys))
	for _, k := range keys {
		name := strings.TrimSuffix(strings.TrimPrefix(k, "checkpoints/"), ".json")
		c, err := s.LoadCheckpoint(name)
		if err != nil {
			return nil, err
		}
		out = append(out, *c)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Name < out[j].Name })
	return out, nil
}

// Assemble 把某一代的卷拼成一个本地稀疏镜像文件：manifest 里有的块从 R2
// 取回并逐个验 sha256，缺失的块留作稀疏空洞（读出来是零）。
func (s *Store) Assemble(gen int64, path string) (*Manifest, error) {
	m, err := s.LoadManifest(gen)
	if err != nil {
		return nil, err
	}
	f, err := os.OpenFile(path, os.O_CREATE|os.O_TRUNC|os.O_RDWR, 0o600)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	if err := f.Truncate(m.VolumeBytes); err != nil {
		return nil, err
	}
	idx := make([]int, 0, len(m.Blocks))
	for k := range m.Blocks {
		n, _ := strconv.Atoi(k)
		idx = append(idx, n)
	}
	sort.Ints(idx)
	var wg sync.WaitGroup
	sem := make(chan struct{}, 8)
	var mu sync.Mutex
	var firstErr error
	for _, n := range idx {
		wg.Add(1)
		sem <- struct{}{}
		go func(n int) {
			defer wg.Done()
			defer func() { <-sem }()
			sum := m.Blocks[strconv.Itoa(n)]
			o, err := s.get(blockKey(sum[len("sha256:"):]))
			if err == nil && (int64(len(o.Body)) != BlockSize || "sha256:"+sha(o.Body) != sum) {
				err = fmt.Errorf("块 %d 校验失败", n)
			}
			if err == nil {
				_, err = f.WriteAt(o.Body, int64(n)*BlockSize)
			}
			if err != nil {
				mu.Lock()
				if firstErr == nil {
					firstErr = err
				}
				mu.Unlock()
			}
		}(n)
	}
	wg.Wait()
	if firstErr != nil {
		return nil, firstErr
	}
	if err := f.Sync(); err != nil {
		return nil, err
	}
	return m, nil
}

// CommitImage 把一个离线改过的镜像提交为新一代：
//  1. 抢租约（卷正被挂载/离线写占用就拒绝）；
//  2. head 必须还停在 baseGen，否则拒绝——拼装之后主干动过，不许覆盖；
//  3. 逐块比对镜像与 baseGen 的 manifest，只上传变化的块（内容寻址、create-only）；
//  4. 写新 manifest（世代号排在全部已有 manifest 之后）；
//  5. CAS 拨 head。顺序仍是块 → manifest → head，与在线路径同一条铁律。
//
// 返回新世代号与变化块数；镜像与 baseGen 无差异时返回 (baseGen, 0, nil)。
func (s *Store) CommitImage(cacheDir, imgPath string, baseGen int64) (int64, int, error) {
	l, err := acquireLease(s, cacheDir)
	if err != nil {
		return 0, 0, err
	}
	defer func() { _ = l.release() }()

	h, hetag, err := s.readHead()
	if err != nil {
		return 0, 0, err
	}
	if h.Generation != baseGen {
		return 0, 0, fmt.Errorf("拒绝离线提交：head 已从 %d 推进到 %d，离线镜像基于旧世代，提交会覆盖新世代", baseGen, h.Generation)
	}
	base, err := s.LoadManifest(baseGen)
	if err != nil {
		return 0, 0, err
	}
	fi, err := os.Stat(imgPath)
	if err != nil {
		return 0, 0, err
	}
	if fi.Size() != base.VolumeBytes {
		return 0, 0, fmt.Errorf("镜像大小 %d 与卷大小 %d 不符", fi.Size(), base.VolumeBytes)
	}
	f, err := os.Open(imgPath)
	if err != nil {
		return 0, 0, err
	}
	defer f.Close()

	blocks := make(map[string]string, len(base.Blocks))
	for k, v := range base.Blocks {
		blocks[k] = v
	}
	changed := 0
	buf := make([]byte, BlockSize)
	nBlocks := base.VolumeBytes / BlockSize
	type up struct {
		sum  string
		data []byte
	}
	var ups []up
	for n := int64(0); n < nBlocks; n++ {
		if _, err := f.ReadAt(buf, n*BlockSize); err != nil {
			return 0, 0, err
		}
		k := strconv.FormatInt(n, 10)
		if bytes.Equal(buf, zeroBlock) {
			if _, ok := blocks[k]; ok {
				delete(blocks, k)
				changed++
			}
			continue
		}
		sum := "sha256:" + sha(buf)
		if blocks[k] == sum {
			continue
		}
		blocks[k] = sum
		changed++
		cp := make([]byte, BlockSize)
		copy(cp, buf)
		ups = append(ups, up{sum: sum, data: cp})
	}
	if changed == 0 {
		return baseGen, 0, nil
	}
	// 块先落：全部 PUT 完成才许写 manifest。
	var wg sync.WaitGroup
	sem := make(chan struct{}, 8)
	var mu sync.Mutex
	var firstErr error
	for _, u := range ups {
		wg.Add(1)
		sem <- struct{}{}
		go func(u up) {
			defer wg.Done()
			defer func() { <-sem }()
			if _, err := s.put(blockKey(u.sum[len("sha256:"):]), u.data, ""); err != nil {
				mu.Lock()
				if firstErr == nil {
					firstErr = err
				}
				mu.Unlock()
			}
		}(u)
	}
	wg.Wait()
	if firstErr != nil {
		return 0, 0, firstErr
	}
	// 新世代号排在所有已有 manifest 之后（与 Volume.Open 同一逻辑）。
	next := h.Generation + 1
	later, err := s.listAfter("manifests/", manifestKey(h.Generation))
	if err != nil {
		return 0, 0, err
	}
	if len(later) > 0 {
		var last int64
		if _, err := fmt.Sscanf(later[len(later)-1], "manifests/%d.json", &last); err != nil {
			return 0, 0, fmt.Errorf("无法解析 %s: %w", later[len(later)-1], err)
		}
		next = last + 1
	}
	parent := h.Generation
	m := &Manifest{Version: 1, Volume: base.Volume, Generation: next, Parent: &parent,
		BlockSize: BlockSize, VolumeBytes: base.VolumeBytes,
		CreatedBy: "ldfs-offline/" + hostname(), CreatedAt: now(),
		Blocks: blocks, BlocksSHA: canonicalSHA(blocks)}
	metag, err := s.put(manifestKey(next), mustJSON(m), "")
	if err != nil {
		return 0, 0, err
	}
	nh := Head{Generation: next, ManifestETag: metag, PrevGeneration: &parent}
	if _, err := s.put("head.json", mustJSON(nh), hetag); err != nil {
		return 0, 0, fmt.Errorf("CAS 拨 head 失败（主干可能刚被别人推进）: %w", err)
	}
	return next, changed, nil
}
