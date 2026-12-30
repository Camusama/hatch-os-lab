// nbdkit 插件：只做块翻译，逻辑全在 ../vol。
// 用法：nbdkit -f -U SOCK ./livedisk.so vol=test-v1 cache=/var/cache/livedisk
// 必须带 -f：Go 运行时不能跨 fork 存活。
package main

import (
	"C"
	"log"
	"os"
	"time"
	"unsafe"

	"hatch-livedisk/vol"
	"libguestfs.org/nbdkit"
)

type plugin struct {
	nbdkit.Plugin
	volID, cache string
	v            *vol.Volume
}

type conn struct {
	nbdkit.Connection
	v *vol.Volume
}

func (p *plugin) Config(k, val string) error {
	switch k {
	case "vol":
		p.volID = val
	case "cache":
		p.cache = val
	default:
		return nbdkit.PluginError{Errmsg: "未知参数 " + k}
	}
	return nil
}

func (p *plugin) ConfigComplete() error {
	if p.volID == "" || p.cache == "" {
		return nbdkit.PluginError{Errmsg: "必须给 vol= 和 cache="}
	}
	return nil
}

func (p *plugin) GetReady() error {
	s, err := vol.NewStore(p.volID)
	if err != nil {
		return err
	}
	// fail-stop：留一点时间让 EIO 应答先回到内核，再退出
	p.v, err = vol.Open(s, p.volID, p.cache, func() {
		time.AfterFunc(300*time.Millisecond, func() { os.Exit(3) })
	})
	if err != nil {
		return err
	}
	p.v.StartSweeping()
	return nil
}

func (p *plugin) Unload() {
	if p.v != nil {
		if err := p.v.Close(); err != nil {
			log.Printf("关闭失败: %v", err)
			os.Exit(3)
		}
	}
}

func (p *plugin) Open(readonly bool) (nbdkit.ConnectionInterface, error) {
	return &conn{v: p.v}, nil
}

func (c *conn) GetSize() (uint64, error) { return uint64(c.v.Size()), nil }
func (c *conn) CanWrite() (bool, error)  { return true, nil }
func (c *conn) CanTrim() (bool, error)   { return true, nil }
func (c *conn) CanZero() (bool, error)   { return true, nil }

// CanFlush 为真时 nbdkit 同时宣告 FUA，并用「写 + Flush」模拟它。
func (c *conn) CanFlush() (bool, error) { return true, nil }

func (c *conn) PRead(b []byte, off uint64, _ uint32) error  { return c.v.ReadAt(b, int64(off)) }
func (c *conn) PWrite(b []byte, off uint64, _ uint32) error { return c.v.WriteAt(b, int64(off)) }
func (c *conn) Flush(uint32) error                          { return c.v.Flush() }
func (c *conn) Trim(n uint32, off uint64, _ uint32) error   { return c.v.Zero(int64(off), int64(n)) }
func (c *conn) Zero(n uint32, off uint64, _ uint32) error   { return c.v.Zero(int64(off), int64(n)) }

//export plugin_init
func plugin_init() unsafe.Pointer {
	log.SetFlags(log.LstdFlags | log.Lmicroseconds)
	return nbdkit.PluginInitialize("livedisk", &plugin{})
}

func main() {}
