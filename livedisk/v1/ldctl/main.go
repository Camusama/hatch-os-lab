// ldctl：建卷、检查点、回滚、看 head、GC。凭据来自环境变量 R2_*。
package main

import (
	"fmt"
	"os"
	"strconv"
	"strings"
	"time"

	"hatch-livedisk/vol"
)

func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, "ldctl:", err)
		os.Exit(1)
	}
}

func run(a []string) error {
	usage := fmt.Errorf("用法: ldctl <卷> init <字节数> | status | checkpoint <名> [备注] | rollback <名> <缓存目录> | gc <缓存目录> [--grace=24h] [--dry-run]")
	if len(a) < 2 {
		return usage
	}
	s, err := vol.NewStore(a[0])
	if err != nil {
		return err
	}
	switch {
	case a[1] == "init" && len(a) == 3:
		n, err := strconv.ParseInt(a[2], 10, 64)
		if err != nil {
			return err
		}
		return vol.Init(s, a[0], n)
	case a[1] == "status" && len(a) == 2:
		out, err := vol.Status(s)
		fmt.Println(out)
		return err
	case a[1] == "checkpoint" && (len(a) == 3 || len(a) == 4):
		c, err := vol.CreateCheckpoint(s, a[2], append(a, "")[3])
		if err == nil {
			fmt.Printf("checkpoint %s -> generation %d\n", c.Name, c.Generation)
		}
		return err
	case a[1] == "rollback" && len(a) == 4:
		from, to, err := vol.Rollback(s, a[2], a[3])
		if err == nil {
			fmt.Printf("head: generation %d -> %d\n", from, to)
		}
		return err
	case a[1] == "gc" && len(a) >= 3:
		grace, dry := 24*time.Hour, false
		for _, f := range a[3:] {
			switch {
			case f == "--dry-run":
				dry = true
			case strings.HasPrefix(f, "--grace="):
				d, err := time.ParseDuration(strings.TrimPrefix(f, "--grace="))
				if err != nil {
					return err
				}
				grace = d
			default:
				return usage
			}
		}
		rep, err := vol.GC(s, a[2], grace, dry)
		if err != nil {
			return err
		}
		fmt.Printf("gc: head=generation %d 桶内块=%d 存活=%d 候选=%d 宽限保留=%d 应删=%d 实删=%d 回收=%d 字节 dry-run=%v\n",
			rep.HeadGeneration, rep.TotalBlocks, rep.LiveBlocks, rep.Candidates, rep.KeptByGrace,
			rep.WouldDelete, rep.Deleted, rep.BytesReclaimed, dry)
		return nil
	}
	return usage
}
