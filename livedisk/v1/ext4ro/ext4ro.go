// Package ext4ro 是一个只读的 ext4 用户态解析器：只顺着超级块、组描述符、
// inode 与 extent 树读数据，不写一个字节。它让「不开机直读」不需要挂载、
// 不需要 root、也不需要宿主机上有任何文件系统工具。
//
// 支持范围（按本项目镜像的实际形态裁剪）：extent 型文件/目录、普通文件、
// 目录线性扫描、符号链接（慢/快）。不支持：inline_data、加密、dx 多级哈希
// 目录的完整遍历（大目录的非叶块会被条目合法性校验挡掉，小目录不受影响）。
package ext4ro

import (
	"encoding/binary"
	"fmt"
	"io"
	"os"
	"sort"
	"strings"
)

const (
	ext4Magic     = 0xEF53
	flagExtents   = 0x00080000
	flagInlineDat = 0x10000000
	sIFMT         = 0o170000
	sIFREG        = 0o100000
	sIFDIR        = 0o040000
	sIFLNK        = 0o120000
)

type FS struct {
	f          *os.File
	bs         int64 // 块大小
	inodeSize  int64
	inodesPer  uint32
	groups     []groupDesc
	roLarge    bool
}

type groupDesc struct {
	inodeTable uint64
}

type Inode struct {
	Num   uint32
	Mode  uint16
	Size  int64
	Flags uint32
	raw   []byte
}

func (i *Inode) IsDir() bool  { return i.Mode&sIFMT == sIFDIR }
func (i *Inode) IsReg() bool  { return i.Mode&sIFMT == sIFREG }
func (i *Inode) IsLink() bool { return i.Mode&sIFMT == sIFLNK }

type Entry struct {
	Name string
	Ino  uint32
	Type uint8 // 与 ext4 dirent file_type 一致：1=普通 2=目录 7=符号链接
}

func Open(path string) (*FS, error) {
	f, err := os.Open(path)
	if err != nil {
		return nil, err
	}
	sb := make([]byte, 1024)
	if _, err := f.ReadAt(sb, 1024); err != nil {
		f.Close()
		return nil, err
	}
	le := binary.LittleEndian
	if le.Uint16(sb[56:]) != ext4Magic {
		f.Close()
		return nil, fmt.Errorf("不是 ext4 镜像（superblock magic 不符）")
	}
	fs := &FS{f: f, inodeSize: 128}
	fs.bs = 1024 << le.Uint32(sb[24:])
	fs.inodesPer = le.Uint32(sb[40:])
	if v := le.Uint16(sb[88:]); v >= 128 {
		fs.inodeSize = int64(v)
	}
	blocksCount := uint64(le.Uint32(sb[4:])) | uint64(le.Uint32(sb[328:]))<<32
	blocksPer := uint64(le.Uint32(sb[32:]))
	ngroups := int((blocksCount + blocksPer - 1) / blocksPer)
	descSize := int64(32)
	if le.Uint32(sb[96:])&0x80 != 0 { // INCOMPAT_64BIT
		if v := le.Uint16(sb[254:]); int64(v) >= 32 {
			descSize = int64(v)
		}
	}
	fs.roLarge = le.Uint32(sb[100:])&0x2 != 0 // RO_COMPAT_LARGE_FILE
	var gdtOff int64
	if fs.bs == 1024 {
		gdtOff = 2048
	} else {
		gdtOff = fs.bs
	}
	gdt := make([]byte, int64(ngroups)*descSize)
	if _, err := f.ReadAt(gdt, gdtOff); err != nil {
		f.Close()
		return nil, err
	}
	for g := 0; g < ngroups; g++ {
		d := gdt[int64(g)*descSize:]
		tab := uint64(le.Uint32(d[8:]))
		if descSize >= 64 {
			tab |= uint64(le.Uint32(d[40:])) << 32
		}
		fs.groups = append(fs.groups, groupDesc{inodeTable: tab})
	}
	return fs, nil
}

func (fs *FS) Close() error { return fs.f.Close() }

func (fs *FS) readInode(num uint32) (*Inode, error) {
	if num == 0 {
		return nil, fmt.Errorf("inode 0 不存在")
	}
	g := (num - 1) / fs.inodesPer
	idx := (num - 1) % fs.inodesPer
	if int(g) >= len(fs.groups) {
		return nil, fmt.Errorf("inode %d 越界", num)
	}
	off := int64(fs.groups[g].inodeTable)*fs.bs + int64(idx)*fs.inodeSize
	raw := make([]byte, fs.inodeSize)
	if _, err := fs.f.ReadAt(raw, off); err != nil {
		return nil, err
	}
	le := binary.LittleEndian
	ino := &Inode{Num: num, Mode: le.Uint16(raw[0:]), Flags: le.Uint32(raw[32:]), raw: raw}
	ino.Size = int64(le.Uint32(raw[4:]))
	if ino.IsReg() && fs.roLarge && fs.inodeSize >= 112 {
		ino.Size |= int64(le.Uint32(raw[108:])) << 32
	}
	if ino.Flags&flagInlineDat != 0 {
		return nil, fmt.Errorf("inode %d 用了 inline_data，本解析器不支持", num)
	}
	return ino, nil
}

// dataExtents 返回 inode 的 (逻辑块号, 物理块号, 块数) 列表；未初始化 extent 以 phys=0 表示零。
func (fs *FS) dataExtents(ino *Inode) ([][3]uint64, error) {
	if ino.Flags&flagExtents == 0 {
		// 老式直接/间接块映射：本项目镜像一律 extent，这里只支持直接块兜底小文件
		le := binary.LittleEndian
		var out [][3]uint64
		for i := 0; i < 12; i++ {
			p := le.Uint32(ino.raw[40+i*4:])
			if p != 0 {
				out = append(out, [3]uint64{uint64(i), uint64(p), 1})
			}
		}
		return out, nil
	}
	return fs.walkExtent(ino.raw[40:100], 0)
}

func (fs *FS) walkExtent(node []byte, depth int) ([][3]uint64, error) {
	le := binary.LittleEndian
	if le.Uint16(node[0:]) != 0xF30A {
		return nil, fmt.Errorf("extent 头 magic 不符")
	}
	entries := int(le.Uint16(node[2:]))
	d := int(le.Uint16(node[6:]))
	var out [][3]uint64
	if d == 0 {
		for i := 0; i < entries; i++ {
			e := node[12+i*12:]
			logical := uint64(le.Uint32(e[0:]))
			ln := uint64(le.Uint16(e[4:]))
			phys := uint64(le.Uint32(e[8:])) | uint64(le.Uint16(e[6:]))<<32
			if ln > 32768 { // 未初始化 extent：读作零
				out = append(out, [3]uint64{logical, 0, ln - 32768})
			} else {
				out = append(out, [3]uint64{logical, phys, ln})
			}
		}
		return out, nil
	}
	for i := 0; i < entries; i++ {
		e := node[12+i*12:]
		leaf := uint64(le.Uint32(e[4:])) | uint64(le.Uint16(e[8:]))<<32
		buf := make([]byte, fs.bs)
		if _, err := fs.f.ReadAt(buf, int64(leaf)*fs.bs); err != nil {
			return nil, err
		}
		sub, err := fs.walkExtent(buf, depth+1)
		if err != nil {
			return nil, err
		}
		out = append(out, sub...)
	}
	return out, nil
}

// ReadAll 读出 inode 的全部数据（按 Size 截断）。
func (fs *FS) ReadAll(ino *Inode) ([]byte, error) {
	if ino.IsLink() && ino.Size < 60 && binary.LittleEndian.Uint16(ino.raw[40:]) != 0xF30A {
		// 快速符号链接：目标就躺在 i_block 区里（没有 extent 头）
		return ino.raw[40 : 40+ino.Size], nil
	}
	exts, err := fs.dataExtents(ino)
	if err != nil {
		return nil, err
	}
	sort.Slice(exts, func(i, j int) bool { return exts[i][0] < exts[j][0] })
	out := make([]byte, 0, ino.Size)
	for _, e := range exts {
		logical, phys, cnt := e[0], e[1], e[2]
		want := int64(cnt) * fs.bs
		// 逻辑空洞补零
		if gap := int64(logical)*fs.bs - int64(len(out)); gap > 0 {
			out = append(out, make([]byte, gap)...)
		}
		if phys == 0 {
			out = append(out, make([]byte, want)...)
			continue
		}
		buf := make([]byte, want)
		if _, err := fs.f.ReadAt(buf, int64(phys)*fs.bs); err != nil && err != io.EOF {
			return nil, err
		}
		out = append(out, buf...)
	}
	if int64(len(out)) > ino.Size {
		out = out[:ino.Size]
	}
	return out, nil
}

// listDir 扫描目录 inode 的数据块，线性解析目录项。
func (fs *FS) listDir(ino *Inode) ([]Entry, error) {
	data, err := fs.ReadAll(ino)
	if err != nil {
		return nil, err
	}
	le := binary.LittleEndian
	var out []Entry
	for base := int64(0); base+8 <= int64(len(data)); base += fs.bs {
		off := base
		end := base + fs.bs
		if end > int64(len(data)) {
			end = int64(len(data))
		}
		for off+8 <= end {
			num := le.Uint32(data[off:])
			recLen := int64(le.Uint16(data[off+4:]))
			nameLen := int64(data[off+6])
			ftype := data[off+7]
			if recLen < 8 || recLen%4 != 0 || nameLen > recLen-8 || off+recLen > end {
				break // 不是普通目录块（例如 dx 内节点），停扫这一块
			}
			if num != 0 && nameLen > 0 {
				name := string(data[off+8 : off+8+nameLen])
				out = append(out, Entry{Name: name, Ino: num, Type: ftype})
			}
			off += recLen
		}
	}
	return out, nil
}

// resolve 把绝对路径解析成 inode。
func (fs *FS) resolve(path string) (*Inode, error) {
	if path == "" {
		path = "/"
	}
	path = "/" + strings.Trim(path, "/")
	cur, err := fs.readInode(2)
	if err != nil {
		return nil, err
	}
	if path == "/" {
		return cur, nil
	}
	for _, part := range strings.Split(strings.Trim(path, "/"), "/") {
		if !cur.IsDir() {
			return nil, fmt.Errorf("%s: 不是目录", path)
		}
		ents, err := fs.listDir(cur)
		if err != nil {
			return nil, err
		}
		found := false
		for _, e := range ents {
			if e.Name == part {
				cur, err = fs.readInode(e.Ino)
				if err != nil {
					return nil, err
				}
				found = true
				break
			}
		}
		if !found {
			return nil, fmt.Errorf("%s: 路径不存在", path)
		}
	}
	return cur, nil
}

func (fs *FS) Stat(path string) (*Inode, error) { return fs.resolve(path) }

func (fs *FS) List(path string) ([]Entry, error) {
	ino, err := fs.resolve(path)
	if err != nil {
		return nil, err
	}
	if !ino.IsDir() {
		return nil, fmt.Errorf("%s: 不是目录", path)
	}
	ents, err := fs.listDir(ino)
	if err != nil {
		return nil, err
	}
	out := ents[:0]
	for _, e := range ents {
		if e.Name != "." && e.Name != ".." {
			out = append(out, e)
		}
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Name < out[j].Name })
	return out, nil
}

// ReadFile 读普通文件；符号链接返回其目标字符串。
func (fs *FS) ReadFile(path string) ([]byte, error) {
	ino, err := fs.resolve(path)
	if err != nil {
		return nil, err
	}
	if ino.IsDir() {
		return nil, fmt.Errorf("%s: 是目录", path)
	}
	return fs.ReadAll(ino)
}
