package vol

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
)

const BlockSize = 1 << 20

// Head 是全卷唯一决定「现在是哪一代」的可变指针。
type Head struct {
	Generation     int64  `json:"generation"`
	ManifestETag   string `json:"manifest_etag"`
	PrevGeneration *int64 `json:"prev_generation"`
}

// Manifest 完整描述一代。Blocks 只列已分配的块，缺失 = 全零。
type Manifest struct {
	Version     int               `json:"version"`
	Volume      string            `json:"volume"`
	Generation  int64             `json:"generation"`
	Parent      *int64            `json:"parent_generation"`
	BlockSize   int64             `json:"block_size"`
	VolumeBytes int64             `json:"volume_bytes"`
	CreatedBy   string            `json:"created_by"`
	CreatedAt   string            `json:"created_at"`
	Blocks      map[string]string `json:"blocks"`
	BlocksSHA   string            `json:"sha256_of_canonical_block_list"`
}

type Checkpoint struct {
	Name       string `json:"name"`
	Generation int64  `json:"generation"`
	Created    string `json:"created"`
	Note       string `json:"note"`
}

func manifestKey(gen int64) string { return fmt.Sprintf("manifests/%020d.json", gen) }
func blockKey(sum string) string   { return "blocks/" + sum[:2] + "/" + sum }
func now() string                  { return time.Now().UTC().Format(time.RFC3339) }

func mustJSON(v any) []byte {
	b, err := json.MarshalIndent(v, "", " ")
	if err != nil {
		panic(err)
	}
	return append(b, '\n')
}

// canonicalSHA：每块一行「块号:sha256:<hex>\n」，按块号升序，对整串取 sha256。
func canonicalSHA(blocks map[string]string) string {
	idx := make([]int, 0, len(blocks))
	for k := range blocks {
		n, _ := strconv.Atoi(k)
		idx = append(idx, n)
	}
	sort.Ints(idx)
	h := sha256.New()
	for _, n := range idx {
		fmt.Fprintf(h, "%d:%s\n", n, blocks[strconv.Itoa(n)])
	}
	return hex.EncodeToString(h.Sum(nil))
}

func (s *Store) readHead() (*Head, string, error) {
	o, err := s.get("head.json")
	if err != nil {
		return nil, "", err
	}
	var h Head
	if err := json.Unmarshal(o.Body, &h); err != nil {
		return nil, "", fmt.Errorf("head.json 解析失败: %w", err)
	}
	return &h, o.ETag, nil
}

var hashRe = regexp.MustCompile(`^sha256:[0-9a-f]{64}$`)

// readManifest 读并核对一代；wantETag 为空时不比 ETag。
func (s *Store) readManifest(gen int64, wantETag string) (*Manifest, string, error) {
	key := manifestKey(gen)
	o, err := s.get(key)
	if err != nil {
		return nil, "", err
	}
	bad := func(f string, a ...any) (*Manifest, string, error) {
		return nil, "", fmt.Errorf("%s 校验失败: %s", key, fmt.Sprintf(f, a...))
	}
	if sum := md5hex(o.Body); sum != o.ETag || (wantETag != "" && sum != wantETag) {
		return bad("正文 MD5 %s，ETag %s，head 记的是 %s", sum, o.ETag, wantETag)
	}
	var m Manifest
	if err := json.Unmarshal(o.Body, &m); err != nil {
		return bad("%v", err)
	}
	if m.Version != 1 || m.Generation != gen || m.BlockSize != BlockSize || m.VolumeBytes <= 0 || m.VolumeBytes%BlockSize != 0 {
		return bad("version/generation/block_size/volume_bytes 不符")
	}
	for k, v := range m.Blocks {
		n, err := strconv.ParseInt(k, 10, 64)
		if err != nil || strconv.FormatInt(n, 10) != k || n < 0 || n >= m.VolumeBytes/BlockSize || !hashRe.MatchString(v) {
			return bad("非法块条目 %q: %q", k, v)
		}
	}
	if canonicalSHA(m.Blocks) != m.BlocksSHA {
		return bad("块清单哈希不符")
	}
	return &m, o.ETag, nil
}

// Init 建一个全零的新卷（第 0 代）。前缀下已有卷就失败，绝不覆盖。
func Init(s *Store, volID string, size int64) error {
	if size <= 0 || size%BlockSize != 0 {
		return fmt.Errorf("卷大小必须是 %d 的正整数倍", BlockSize)
	}
	m := Manifest{Version: 1, Volume: volID, BlockSize: BlockSize, VolumeBytes: size,
		CreatedBy: "ldctl-init/" + randomID(), CreatedAt: now(), Blocks: map[string]string{}}
	m.BlocksSHA = canonicalSHA(m.Blocks)
	etag, err := s.put(manifestKey(0), mustJSON(m), "")
	if err != nil {
		return err
	}
	_, err = s.put("head.json", mustJSON(Head{ManifestETag: etag}), "")
	return err
}

var nameRe = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`)

// CreateCheckpoint 给 head 当前这一代起个名字。调用方负责先让文件系统静止并 flush。
func CreateCheckpoint(s *Store, name, note string) (*Checkpoint, error) {
	if !nameRe.MatchString(name) {
		return nil, fmt.Errorf("检查点名不合法: %q", name)
	}
	h, _, err := s.readHead()
	if err != nil {
		return nil, err
	}
	c := &Checkpoint{Name: name, Generation: h.Generation, Created: now(), Note: note}
	_, err = s.put("checkpoints/"+name+".json", mustJSON(c), "")
	return c, err
}

// Rollback 把 head 拨回检查点那一代。必须先卸载并停掉守护进程：这里会去拿租约，拿不到就拒绝。
func Rollback(s *Store, name, cacheDir string) (from, to int64, err error) {
	if !nameRe.MatchString(name) {
		return 0, 0, fmt.Errorf("检查点名不合法: %q", name)
	}
	l, err := acquireLease(s, cacheDir)
	if err != nil {
		return 0, 0, err
	}
	defer func() { err = errors.Join(err, l.release()) }()
	o, err := s.get("checkpoints/" + name + ".json")
	if err != nil {
		return 0, 0, err
	}
	var c Checkpoint
	if err := json.Unmarshal(o.Body, &c); err != nil {
		return 0, 0, err
	}
	_, metag, err := s.readManifest(c.Generation, "")
	if err != nil {
		return 0, 0, err
	}
	h, hetag, err := s.readHead()
	if err != nil {
		return 0, 0, err
	}
	if h.Generation == c.Generation {
		return h.Generation, c.Generation, nil
	}
	_, err = s.put("head.json", mustJSON(Head{Generation: c.Generation, ManifestETag: metag, PrevGeneration: &h.Generation}), hetag)
	return h.Generation, c.Generation, err
}

// Status 返回 head.json 原文。
func Status(s *Store) (string, error) {
	o, err := s.get("head.json")
	if err != nil {
		return "", err
	}
	return strings.TrimSpace(string(o.Body)), nil
}

func hostname() string { h, _ := os.Hostname(); return h }
