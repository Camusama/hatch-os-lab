package vol

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"
)

const (
	leaseFresh     = 90 * time.Second
	heartbeatEvery = 25 * time.Second
)

// Lease 只防「自己重复挂载」，不是 fencing：真正挡住第二个写者提交的是 head.json 的 CAS。
type Lease struct {
	Owner     string `json:"owner"`
	State     string `json:"state"` // held | released
	Acquired  string `json:"acquired"`
	Heartbeat string `json:"heartbeat"`
	Seq       int64  `json:"seq"` // 每次续约 +1，保证每次正文（从而 ETag）都不同
}

type heldLease struct {
	s    *Store
	mu   sync.Mutex
	l    Lease
	etag string
	lock *os.File
}

func randomID() string {
	b := make([]byte, 8)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}

// ownerID 存在缓存目录里：同一缓存目录重启后还是「自己」，可以马上重开；
// 缓存删了就是新主人，得等旧租约过期（或对方正常释放）。
func ownerID(dir string) (string, error) {
	p := filepath.Join(dir, "owner-id")
	b, err := os.ReadFile(p)
	if err == nil && len(strings.TrimSpace(string(b))) > 0 {
		return strings.TrimSpace(string(b)), nil
	}
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return "", err
	}
	id := hostname() + "/" + randomID()
	return id, os.WriteFile(p, []byte(id+"\n"), 0o600)
}

func acquireLease(s *Store, dir string) (*heldLease, error) {
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, err
	}
	// flock 随进程死亡自动释放：拿到锁 = 用这个缓存目录的上一个进程确实死了，
	// 所以下面看到租约主人是「自己」时可以放心接着用。
	f, err := os.OpenFile(filepath.Join(dir, "lock"), os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		return nil, err
	}
	if err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		f.Close()
		return nil, fmt.Errorf("拒绝打开：缓存目录 %s 正被另一个守护进程占用", dir)
	}
	h, err := takeLease(s, dir)
	if err != nil {
		f.Close()
		return nil, err
	}
	h.lock = f
	return h, nil
}

func takeLease(s *Store, dir string) (*heldLease, error) {
	id, err := ownerID(dir)
	if err != nil {
		return nil, err
	}
	h := &heldLease{s: s}
	o, err := s.get("lease.json")
	switch {
	case errors.Is(err, ErrNotFound):
	case err != nil:
		return nil, err
	default:
		var cur Lease
		if err := json.Unmarshal(o.Body, &cur); err != nil {
			return nil, fmt.Errorf("lease.json 解析失败: %w", err)
		}
		if cur.State != "released" && cur.Owner != id && o.Age < leaseFresh {
			return nil, fmt.Errorf("拒绝以可写方式打开：租约由 %s 持有，最后心跳在 %.0f 秒前（<%.0f 秒算新鲜）；我是 %s",
				cur.Owner, o.Age.Seconds(), leaseFresh.Seconds(), id)
		}
		h.etag, h.l.Seq = o.ETag, cur.Seq
	}
	h.l.Owner, h.l.State, h.l.Acquired = id, "held", now()
	if err := h.write(); err != nil {
		return nil, fmt.Errorf("抢租约失败: %w", err)
	}
	return h, nil
}

func (h *heldLease) write() error {
	h.l.Seq++
	h.l.Heartbeat = now()
	etag, err := h.s.put("lease.json", mustJSON(h.l), h.etag)
	if err == nil {
		h.etag = etag
	}
	return err
}

func (h *heldLease) beat() error {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.write()
}

// release 标记释放并放开本机锁。
func (h *heldLease) release() error {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.l.State = "released"
	err := h.write()
	h.lock.Close()
	return err
}
