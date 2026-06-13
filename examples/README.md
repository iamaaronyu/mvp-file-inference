# 使用示例

| 文件 | 说明 | 是否需要外部服务 |
|------|------|------------------|
| [`quickstart.py`](quickstart.py) | 端到端 demo：进程内拉起两个服务（vLLM 用 mock），SDK 一次 `upload()` 自动分片大文件 → `infer()` 推理 | 否，直接 `python examples/quickstart.py` |
| [`upload_with_sdk.py`](upload_with_sdk.py) | 对接**真实网关**的最小 Python 用法 | 是，需要运行中的 File Service / Inference API |
| [`upload_chunked_curl.sh`](upload_chunked_curl.sh) | 用 curl 手撸**原始分片协议**，给非 Python 客户端参考 | 是 |

## 快速体验（无需任何外部依赖）

```bash
python examples/quickstart.py
```

输出会展示：`upload()` 把一个 3 页 PDF 自动切成 4 片上传、服务端重组、下载校验逐字节一致、再用 `file_id` 推理 —— 整个过程调用方看不到分片细节。

## 对接真实部署

```bash
export INFER_GATEWAY=http://your-gateway:8080      # File Service
export INFER_INFERENCE=http://your-gateway:8081    # Inference API
export INFER_TENANT=tenant-a
python examples/upload_with_sdk.py /path/to/big.pdf "请总结这份文档"
```

非 Python 团队可参考 curl 版协议：

```bash
PART_SIZE=8388608 ./examples/upload_chunked_curl.sh /path/to/big.pdf http://your-gateway:8080 tenant-a
```
