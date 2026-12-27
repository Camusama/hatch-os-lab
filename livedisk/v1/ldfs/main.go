// ldfs：不开机直读/直写工具。一次一进程，干完就退，不是常驻服务。
//
// 读：凭 R2 的 head/manifest 把某一代的块拼成本地稀疏镜像，用包内纯 Go
// ext4 解析器（../ext4ro）列目录、读文件——不挂载、不需要 root、不依赖
// fileserver 容器，fileserver 停着照样读。
//
// 写：同一条用户态路径——拼镜像 → 先验 fsck 干净 → debugfs -w 改镜像 →
// 只上传变化块 → 新 manifest → CAS 拨 head（vol.CommitImage）。写前必须
// 抢到租约：卷被挂载时租约新鲜，直接拒绝。
//
// 凭据只从环境变量 R2_* 读（宿主侧由 ldfs.sh 从仓库 .env 注入）。
package main

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"

	"hatch-livedisk/ext4ro"
	"hatch-livedisk/vol"
)

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, "ldfs:", err)
		os.Exit(1)
	}
}

type opts struct {
	gen   int64
	at    string
	pos   []string
}

func parse(a []string) (*opts, error) {
	o := &opts{gen: -1}
	for i := 0; i < len(a); i++ {
		switch a[i] {
		case "--gen":
			if i+1 >= len(a) {
				return nil, fmt.Errorf("--gen 缺参数")
			}
			i++
			n, err := strconv.ParseInt(a[i], 10, 64)
			if err != nil {
				return nil, err
			}
			o.gen = n
		case "--at":
			if i+1 >= len(a) {
				return nil, fmt.Errorf("--at 缺参数")
			}
			i++
			o.at = a[i]
		default:
			o.pos = append(o.pos, a[i])
		}
	}
	return o, nil
}

func run(a []string) error {
	if len(a) < 2 {
		return fmt.Errorf("用法: ldfs <卷> head|checkpoints|ls|cat|stat|assemble|put|rm|mkdir ... [--gen N|--at 检查点]")
	}
	volID, cmd := a[0], a[1]
	o, err := parse(a[2:])
	if err != nil {
		return err
	}
	s, err := vol.NewStore(volID)
	if err != nil {
		return err
	}
	switch cmd {
	case "head":
		out, err := vol.Status(s)
		if err != nil {
			return err
		}
		fmt.Println(out)
		return nil
	case "checkpoints":
		cs, err := s.ListCheckpoints()
		if err != nil {
			return err
		}
		for _, c := range cs {
			fmt.Printf("%s\tgeneration %d\t%s\t%s\n", c.Name, c.Generation, c.Created, c.Note)
		}
		return nil
	case "ls", "cat", "stat":
		path := "/"
		if len(o.pos) > 0 {
			path = o.pos[0]
		}
		return withImage(s, o, func(img string) error {
			fs, err := ext4ro.Open(img)
			if err != nil {
				return err
			}
			defer fs.Close()
			switch cmd {
			case "ls":
				ents, err := fs.List(path)
				if err != nil {
					return err
				}
				for _, e := range ents {
					fmt.Printf("%d\t%d\t%s\n", e.Ino, e.Type, e.Name)
				}
				return nil
			case "stat":
				ino, err := fs.Stat(path)
				if err != nil {
					return err
				}
				fmt.Printf("inode=%d mode=%06o size=%d flags=%08x\n", ino.Num, ino.Mode, ino.Size, ino.Flags)
				return nil
			default: // cat
				b, err := fs.ReadFile(path)
				if err != nil {
					return err
				}
				_, err = os.Stdout.Write(b)
				return err
			}
		})
	case "assemble":
		if len(o.pos) < 1 {
			return fmt.Errorf("用法: ldfs <卷> assemble <输出镜像> [--gen N|--at 检查点]")
		}
		gen, err := s.ResolveGeneration(o.gen, o.at)
		if err != nil {
			return err
		}
		m, err := s.Assemble(gen, o.pos[0])
		if err != nil {
			return err
		}
		fmt.Fprintf(os.Stderr, "assembled generation=%d blocks=%d bytes=%d -> %s\n", m.Generation, len(m.Blocks), m.VolumeBytes, o.pos[0])
		return nil
	case "put", "rm", "mkdir":
		return offlineWrite(s, volID, cmd, o)
	}
	return fmt.Errorf("未知命令 %q", cmd)
}

// withImage 把选定世代拼到临时镜像，跑 f，然后删掉。
func withImage(s *vol.Store, o *opts, f func(img string) error) error {
	gen, err := s.ResolveGeneration(o.gen, o.at)
	if err != nil {
		return err
	}
	dir, err := os.MkdirTemp("", "ldfs-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(dir)
	img := filepath.Join(dir, "vol.img")
	if _, err := s.Assemble(gen, img); err != nil {
		return err
	}
	return f(img)
}

func findTool(name string) (string, error) {
	if v := os.Getenv(strings.ToUpper(name) + "_BIN"); v != "" {
		return v, nil
	}
	if p, err := exec.LookPath(name); err == nil {
		return p, nil
	}
	for _, p := range []string{"/opt/homebrew/opt/e2fsprogs/sbin/" + name, "/usr/sbin/" + name, "/sbin/" + name} {
		if _, err := os.Stat(p); err == nil {
			return p, nil
		}
	}
	return "", fmt.Errorf("找不到 %s（写路径需要 e2fsprogs；macOS: brew install e2fsprogs）", name)
}

func runTool(name string, args ...string) (string, error) {
	p, err := findTool(name)
	if err != nil {
		return "", err
	}
	c := exec.Command(p, args...)
	var out strings.Builder
	c.Stdout = &out
	c.Stderr = &out
	err = c.Run()
	return out.String(), err
}

// offlineWrite 是离线写全流程。base 永远是当前 head：CommitImage 会再核一次。
func offlineWrite(s *vol.Store, volID, cmd string, o *opts) error {
	if o.gen >= 0 || o.at != "" {
		return fmt.Errorf("离线写只能基于当前 head（不许用 --gen/--at，那是读和续跑的语义）")
	}
	head, _, err := s.LoadHead()
	if err != nil {
		return err
	}
	dir, err := os.MkdirTemp("", "ldfs-w-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(dir)
	img := filepath.Join(dir, "vol.img")
	if _, err := s.Assemble(head.Generation, img); err != nil {
		return err
	}
	// 改之前先验干净：带未重放 journal 的镜像不许离线改，宁可拒绝。
	if out, err := runTool("e2fsck", "-fn", img); err != nil {
		return fmt.Errorf("离线写拒绝：镜像 fsck 不干净（%v）\n%s", err, out)
	}
	// debugfs 改镜像（用户态，不挂载）。
	switch cmd {
	case "put":
		if len(o.pos) != 2 {
			return fmt.Errorf("用法: ldfs <卷> put <本地文件> <卷内路径>")
		}
		local, remote := o.pos[0], o.pos[1]
		if !strings.HasPrefix(remote, "/") {
			remote = "/" + remote
		}
		// 已存在先删：debugfs write 不覆盖同名文件。
		if fs, err := ext4ro.Open(img); err == nil {
			_, serr := fs.Stat(remote)
			fs.Close()
			if serr == nil {
				if out, err := runTool("debugfs", "-w", "-R", "rm "+remote, img); err != nil {
					return fmt.Errorf("debugfs rm 旧文件失败: %v\n%s", err, out)
				}
			}
		}
		if out, err := runTool("debugfs", "-w", "-R", "write "+local+" "+remote, img); err != nil {
			return fmt.Errorf("debugfs write 失败: %v\n%s", err, out)
		}
	case "rm":
		if len(o.pos) != 1 {
			return fmt.Errorf("用法: ldfs <卷> rm <卷内路径>")
		}
		if out, err := runTool("debugfs", "-w", "-R", "rm "+o.pos[0], img); err != nil {
			return fmt.Errorf("debugfs rm 失败: %v\n%s", err, out)
		}
	case "mkdir":
		if len(o.pos) != 1 {
			return fmt.Errorf("用法: ldfs <卷> mkdir <卷内路径>")
		}
		if out, err := runTool("debugfs", "-w", "-R", "mkdir "+o.pos[0], img); err != nil {
			return fmt.Errorf("debugfs mkdir 失败: %v\n%s", err, out)
		}
	}
	// 改完再验一次：debugfs 写坏了不许提交。
	if out, err := runTool("e2fsck", "-fn", img); err != nil {
		return fmt.Errorf("离线写中止：改后镜像 fsck 不干净（%v）\n%s", err, out)
	}
	cacheDir := os.Getenv("LDFS_CACHE_DIR")
	if cacheDir == "" {
		home, _ := os.UserHomeDir()
		cacheDir = filepath.Join(home, ".cache", "ldfs", volID)
	}
	gen, changed, err := s.CommitImage(cacheDir, img, head.Generation)
	if err != nil {
		return err
	}
	if changed == 0 {
		fmt.Printf("无变化，head 仍在 generation %d\n", gen)
	} else {
		fmt.Printf("离线提交完成：generation %d -> %d，变化块 %d\n", head.Generation, gen, changed)
	}
	return nil
}
