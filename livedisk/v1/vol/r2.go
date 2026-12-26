// Package vol 是活盘的全部存储逻辑：内容寻址块 + 不可变 manifest + head.json 指针。
// nbdkit 插件（../plugin）和命令行（../ldctl）都只是它的薄壳。
package vol

import (
	"bytes"
	"context"
	"crypto/md5"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"strings"
	"time"

	"github.com/aws/aws-sdk-go-v2/aws"
	awsmw "github.com/aws/aws-sdk-go-v2/aws/middleware"
	"github.com/aws/aws-sdk-go-v2/aws/retry"
	"github.com/aws/aws-sdk-go-v2/credentials"
	"github.com/aws/aws-sdk-go-v2/service/s3"
	smithyhttp "github.com/aws/smithy-go/transport/http"
)

var (
	ErrNotFound     = errors.New("对象不存在")
	ErrPrecondition = errors.New("条件写失败（412）：对象已被别人改动或已存在")
)

// Store 是一个卷前缀（如 vol/test-v1/）下的对象读写。
type Store struct {
	c      *s3.Client
	bucket string
	prefix string
}

// NewStore 只从环境变量 R2_* 取凭据。
func NewStore(volID string) (*Store, error) {
	if volID == "" || strings.ContainsAny(volID, "/ ") {
		return nil, fmt.Errorf("卷名不合法: %q", volID)
	}
	env := map[string]string{}
	for _, k := range []string{"R2_ENDPOINT", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"} {
		if env[k] = os.Getenv(k); env[k] == "" {
			return nil, fmt.Errorf("缺环境变量 %s", k)
		}
	}
	c := s3.New(s3.Options{
		Region:       "auto",
		BaseEndpoint: aws.String(env["R2_ENDPOINT"]),
		UsePathStyle: true,
		Credentials:  credentials.NewStaticCredentialsProvider(env["R2_ACCESS_KEY_ID"], env["R2_SECRET_ACCESS_KEY"], ""),
		HTTPClient:   &http.Client{Timeout: 30 * time.Second},
		// 不附加 CRC32 trailer：正文 sha256 已在 SigV4 签名里，回来再对 ETag(MD5)。
		RequestChecksumCalculation: aws.RequestChecksumCalculationWhenRequired,
		ResponseChecksumValidation: aws.ResponseChecksumValidationWhenRequired,
		Retryer: retry.NewStandard(func(o *retry.StandardOptions) {
			o.MaxAttempts = 6
			o.MaxBackoff = 5 * time.Second
			o.Retryables = append([]retry.IsErrorRetryable{
				retry.RetryableHTTPStatusCode{Codes: map[int]struct{}{429: {}}},
			}, o.Retryables...)
		}),
	})
	return &Store{c: c, bucket: env["R2_BUCKET"], prefix: "vol/" + volID + "/"}, nil
}

func httpStatus(err error) int {
	var re *smithyhttp.ResponseError
	if errors.As(err, &re) {
		return re.HTTPStatusCode()
	}
	return 0
}

// object 是一次 GET 的结果。Age 只用服务端的两个时钟（Date − Last-Modified），不看本机时钟。
type object struct {
	Body []byte
	ETag string
	Age  time.Duration
}

func (s *Store) get(key string) (*object, error) {
	out, err := s.c.GetObject(context.Background(), &s3.GetObjectInput{
		Bucket: &s.bucket, Key: aws.String(s.prefix + key)})
	if err != nil {
		// NoSuchBucket 也是 404，不能当成「对象不存在」
		if httpStatus(err) == 404 && strings.Contains(err.Error(), "NoSuchKey") {
			return nil, fmt.Errorf("GET %s: %w", key, ErrNotFound)
		}
		return nil, fmt.Errorf("GET %s: %w", key, err)
	}
	defer out.Body.Close()
	body, err := io.ReadAll(out.Body)
	if err != nil {
		return nil, fmt.Errorf("GET %s: 读正文: %w", key, err)
	}
	o := &object{Body: body, ETag: strings.Trim(aws.ToString(out.ETag), `"`)}
	if now, ok := awsmw.GetServerTime(out.ResultMetadata); ok && out.LastModified != nil {
		o.Age = now.Sub(*out.LastModified)
	}
	return o, nil
}

func md5hex(b []byte) string { h := md5.Sum(b); return hex.EncodeToString(h[:]) }

// put 是唯一的写入口，永远带条件：ifMatch 为空 = create-only（If-None-Match: *），
// 非空 = CAS（If-Match）。返回新 ETag，且已核对它等于正文的 MD5。
//
// 应答丢失后 SDK 会自动重试，而第一次可能其实已生效，重试便吃到 412。
// 所以失败时回读一次：远端内容与要写的逐字节相同，就是自己写成了。
func (s *Store) put(key string, body []byte, ifMatch string) (string, error) {
	in := &s3.PutObjectInput{Bucket: &s.bucket, Key: aws.String(s.prefix + key), Body: bytes.NewReader(body)}
	if ifMatch == "" {
		in.IfNoneMatch = aws.String("*")
	} else {
		in.IfMatch = aws.String(`"` + ifMatch + `"`)
	}
	want := md5hex(body)
	out, err := s.c.PutObject(context.Background(), in)
	if err == nil {
		if got := strings.Trim(aws.ToString(out.ETag), `"`); got != want {
			return "", fmt.Errorf("PUT %s: 返回 ETag %s 与正文 MD5 %s 不符", key, got, want)
		}
		return want, nil
	}
	if o, gerr := s.get(key); gerr == nil && bytes.Equal(o.Body, body) {
		return want, nil
	}
	if httpStatus(err) == 412 {
		return "", fmt.Errorf("PUT %s: %w", key, ErrPrecondition)
	}
	return "", fmt.Errorf("PUT %s: %w", key, err)
}

type objInfo struct {
	Key          string // 去掉卷前缀的键
	Size         int64
	LastModified time.Time
}

// listObjects 列出 dir 下全部对象及大小、修改时间（供 GC 用）。
func (s *Store) listObjects(dir string) ([]objInfo, error) {
	in := &s3.ListObjectsV2Input{Bucket: &s.bucket, Prefix: aws.String(s.prefix + dir)}
	var out []objInfo
	p := s3.NewListObjectsV2Paginator(s.c, in)
	for p.HasMorePages() {
		page, err := p.NextPage(context.Background())
		if err != nil {
			return nil, fmt.Errorf("LIST %s: %w", dir, err)
		}
		for _, o := range page.Contents {
			oi := objInfo{Key: strings.TrimPrefix(aws.ToString(o.Key), s.prefix), Size: aws.ToInt64(o.Size)}
			if o.LastModified != nil {
				oi.LastModified = *o.LastModified
			}
			out = append(out, oi)
		}
	}
	return out, nil
}

// delete 删一个对象。R2 删除免费且幂等：对象不存在也算成功。
func (s *Store) delete(key string) error {
	if _, err := s.c.DeleteObject(context.Background(), &s3.DeleteObjectInput{
		Bucket: &s.bucket, Key: aws.String(s.prefix + key)}); err != nil {
		return fmt.Errorf("DELETE %s: %w", key, err)
	}
	return nil
}

// listAfter 按字典序列出 dir 下、排在 after 之后的全部键（去掉卷前缀）。
func (s *Store) listAfter(dir, after string) ([]string, error) {
	in := &s3.ListObjectsV2Input{Bucket: &s.bucket, Prefix: aws.String(s.prefix + dir)}
	if after != "" {
		in.StartAfter = aws.String(s.prefix + after)
	}
	var keys []string
	p := s3.NewListObjectsV2Paginator(s.c, in)
	for p.HasMorePages() {
		out, err := p.NextPage(context.Background())
		if err != nil {
			return nil, fmt.Errorf("LIST %s: %w", dir, err)
		}
		for _, o := range out.Contents {
			keys = append(keys, strings.TrimPrefix(aws.ToString(o.Key), s.prefix))
		}
	}
	return keys, nil
}
