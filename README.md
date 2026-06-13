# File Service + EFS + vLLM-Ascend 多模态推理 MVP

按 4+1 视图设计实现。解决现网 Proxy 拦截 >10MB 请求体的问题：把"推理时直接上传 base64 大文件"改为**先上传拿 `file_id`，推理时只传 `file_id`**。

```
原方案:  infer(prompt + base64文件)
MVP方案: uploadFile(file) → file_id;  infer(prompt + file_id)
```

推理后端：vLLM-Ascend + Qwen3.5VL-235B（OpenAI 兼容接口）。

---

## 架构

```
   FileClient SDK  (upload() 自动分片，对调用方透明)
                │
          API Gateway  (拦截 >10MB 请求体 → 所以大文件必须分片)
                │
      ┌─────────┴─────────┐
 File Service        Inference API
   /v1/files        /v1/chat/completions
   /v1/files/uploads (分片)
      │                   │
      └─────────┬─────────┘
                │
               EFS  ──────►  vLLM-Ascend (Qwen3.5VL-235B)
```

- **FileClient SDK** — `upload()` 内部自动判断单次/分片、切分、重试、续传、合并（对调用方透明）
- **File Service** — 单次上传 + 分片上传、查询、下载、EFS 存储、元数据管理（交付清单 1-4）
- **Inference API** — File Resolver、PDF/Image 预处理、vLLM Adapter、`file_id` 推理（清单 5-9）
- **Cleanup** — 过期文件 + 孤儿分片会话清理任务（清单 10）

EFS 目录布局（物理视图）：

```
/mnt/infer-files/{tenant_id}/
    {file_id}/
        raw.{ext}        # 原始文件（原子写入）
        meta.json        # 冗余元数据快照
        preprocess/      # PDF 渲染页缓存 page-1.png ...
    _uploads/{upload_id}/ # 分片上传中转区
        parts/000001.part # 各分片独立落盘，complete 后重组并删除
```

## 代码结构（开发视图）

```
src/infer_files/
├── client.py            # 客户端 SDK：FileClient.upload() 自动分片/续传（对调用方透明）
├── config.py            # 环境配置 (INFER_ 前缀)
├── db.py                # SQLAlchemy 引擎/会话
├── models.py            # infer_files 表 + API schema
├── repository.py        # 元数据 CRUD（file repository）
├── errors.py            # 领域错误 → HTTP 映射
├── deps.py              # FastAPI 依赖（租户、存储、错误处理）
├── storage/efs.py       # EFS 存储后端（流式写、sha256、原子 rename）
├── file_service/        # 上传 API + 业务逻辑
│   ├── service.py          # 单次上传 / 查询 / 删除
│   ├── upload_session.py   # 分片上传协议服务端：initiate/part/complete/abort
│   └── app.py
├── inference_api/       # 推理侧
│   ├── resolver.py      # File Resolver：解析+权限+过期校验
│   ├── preprocess/      # pdf.py / image.py / dispatch.py
│   ├── vllm_adapter.py  # vLLM-Ascend HTTP 客户端
│   ├── chat.py          # file_id → 多模态消息编排
│   └── app.py
└── cleanup/worker.py    # 过期清理任务
```

## 元数据模型

`sql/schema.sql` 为权威 DDL（应用启动时也会用 SQLAlchemy 自动建表）。
`status ∈ {active, expired, deleted}`；`expires_at = created_at + INFER_FILE_TTL_SECONDS`。

---

## 本地运行

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt        # 公司网络如遇 SSL 报错，加 --trusted-host pypi.org --trusted-host files.pythonhosted.org

cp .env.example .env                    # 按需修改 EFS 路径 / DB / vLLM 地址

# File Service（端口 8080）
uvicorn infer_files.file_service.app:app --reload --port 8080
# Inference API（端口 8081，另开一个终端）
uvicorn infer_files.inference_api.app:app --reload --port 8081
```

或一键起全套（含 cleanup 定时容器）：

```bash
docker compose up --build
```

> 注：`requirements.txt` 已包含 `PyMuPDF`（PDF→页图渲染，VL 模型需要图像输入）。
> 在受限/纯文本环境如未安装 PyMuPDF，PDF 预处理会自动降级为 `pypdf` 文本抽取。

---

## API 用法

所有请求通过 `X-Tenant-Id` 头标识租户（由网关在鉴权后注入；本地缺省为 `default`）。

### 1) 上传文件 → 拿 file_id

```bash
curl -X POST http://localhost:8080/v1/files \
  -H "X-Tenant-Id: tenant-a" \
  -F "file=@./report.pdf"
# => {"file_id":"file-ab12...","mime_type":"application/pdf","size_bytes":...,"status":"active",...}
```

请求体以流式写入 EFS，不在内存缓存整文件 —— 这正是支持 >10MB 大文件的关键。
超出 `INFER_MAX_UPLOAD_BYTES` 返回 413；mime 不在白名单返回 415。

### 1a) 推荐：用客户端 SDK，分片对调用方不可见

分片**必须在客户端**完成（网关会拦截大 body，服务端不可能一次收到整个大文件），但 SDK 把它彻底封装起来 —— 调用方只调一次 `upload()` 拿到 `file_id`，看不到 `upload_id`/分片/重组：

```python
from infer_files import FileClient

with FileClient("http://gateway", tenant_id="tenant-a") as fc:
    file_id = fc.upload("/path/to/big.pdf")["file_id"]   # 自动判断单次 or 分片
    result  = fc.infer("总结这份文档", file_id)            # 直接基于 file_id 推理
```

`upload()` 内部自动：判断文件大小走单次还是分片 → 按 `part_size` 切分 → 逐片上传（带重试）→ 查询服务端已有分片做**续传** → 调 complete 触发服务端重组校验 → 返回 `file_id`。出错会自动 abort 清理会话。`source` 支持路径、`bytes`、文件对象；mime 可从扩展名推断。

下面的 1b 是 SDK 内部用到的**原始 HTTP 协议**，仅当你要用非 Python 客户端时才需要手动拼。

### 1b) 底层协议：分片 / 断点续传上传

每片 < `INFER_MAX_PART_BYTES`（默认 8MB，留在 10MB Proxy 限制以下），在 EFS 端重组，重组后产出的 `file_id` 与单次上传完全一致。

```bash
# 1. 初始化会话（声明总大小，可选 sha256 做完整性校验）
curl -X POST http://localhost:8080/v1/files/uploads \
  -H "X-Tenant-Id: tenant-a" -H "Content-Type: application/json" \
  -d '{"filename":"big.pdf","mime_type":"application/pdf","total_size":314572800,"sha256":"<可选>"}'
# => {"upload_id":"upload-...","status":"uploading","max_part_bytes":8388608,...}

# 2. 逐片 PUT（原始字节作为 body；可并发、可乱序）
curl -X PUT http://localhost:8080/v1/files/uploads/{upload_id}/parts/1 \
  -H "X-Tenant-Id: tenant-a" --data-binary @part-001.bin
# ... parts/2, parts/3 ...

# 3. 查询已收到的分片（断点续传：只补传缺失的 part_number）
curl http://localhost:8080/v1/files/uploads/{upload_id} -H "X-Tenant-Id: tenant-a"
# => {"received_parts":[1,3],"received_bytes":...}   # 知道 part 2 丢了，重传即可

# 4. 完成 → EFS 端按序重组、校验 size+sha256 → file_id
curl -X POST http://localhost:8080/v1/files/uploads/{upload_id}/complete -H "X-Tenant-Id: tenant-a"
# => {"file_id":"file-...","status":"active",...}     # 之后就和普通文件一样用

# 中止并清理
curl -X DELETE http://localhost:8080/v1/files/uploads/{upload_id} -H "X-Tenant-Id: tenant-a"
```

要点：
- **大小校验分两层**：单片 ≤ `INFER_MAX_PART_BYTES`（413），总大小 ≤ `INFER_MAX_UPLOAD_BYTES`（initiate 时声明超限即 413；complete 时实际超限再次拦截）。
- **断点续传**：分片以独立文件落在 EFS（`{tenant}/_uploads/{upload_id}/parts/`），"哪些片到了"靠列目录得出，进程重启也不丢。
- **完整性**：complete 时校验实际字节数 == 声明 `total_size`，以及 `sha256`（如提供），不一致返回 409。
- **幂等**：重复 complete 返回同一个 `file_id`。
- 未完成的会话超时后由清理任务连同孤儿分片一并回收。

### 2) 查询 / 下载 / 删除

```bash
curl http://localhost:8080/v1/files/{file_id}          -H "X-Tenant-Id: tenant-a"
curl http://localhost:8080/v1/files/{file_id}/content  -H "X-Tenant-Id: tenant-a" -o out.pdf
curl -X DELETE http://localhost:8080/v1/files/{file_id} -H "X-Tenant-Id: tenant-a"
```

跨租户访问一律返回 404（不泄露文件是否存在）。

### 3) 基于 file_id 推理

便捷写法（设计文档里的 `prompt + file_id`）：

```bash
curl -X POST http://localhost:8081/v1/chat/completions \
  -H "X-Tenant-Id: tenant-a" -H "Content-Type: application/json" \
  -d '{"prompt": "总结这份文档", "file_id": "file-ab12..."}'
```

OpenAI 风格 messages 写法（可在内容里混排多个 `file_id`）：

```bash
curl -X POST http://localhost:8081/v1/chat/completions \
  -H "X-Tenant-Id: tenant-a" -H "Content-Type: application/json" \
  -d '{
        "messages": [{
          "role": "user",
          "content": [
            {"type": "text", "text": "对比这两张图"},
            {"type": "file_id", "file_id": "file-aaa"},
            {"type": "file_id", "file_id": "file-bbb"}
          ]
        }]
      }'
```

推理流：`file_id → Resolver(权限/过期校验) → Preprocessor(PDF→页图 / Image→归一化) →
展开为 OpenAI 多模态 content parts → vLLM Adapter → Qwen3.5VL-235B`，
响应体直接透传 vLLM 的 OpenAI 格式结果。

错误码：404 文件不存在 / 403 跨租户 / 410 已过期或已删除 / 415 不支持的类型 / 502 vLLM 上游错误。

---

## 文件清理任务（清单 10）

扫描 `expires_at` 已过期的文件，删除 EFS 目录并把元数据置为 `deleted`；同时回收超时未完成的分片上传会话及其孤儿分片。幂等可重入：

```bash
python scripts/run_cleanup.py
```

生产环境用 k8s CronJob 或 docker-compose 的 `cleanup` 容器定时触发。

---

## 运行示例脚本

`examples/quickstart.py` 是一个**零依赖外部服务**的可运行 demo：进程内拉起 File Service + Inference API（vLLM 用 mock），演示 SDK 一次 `upload()` 自动分片大文件 → `infer()` 推理：

```bash
python examples/quickstart.py
```

`examples/upload_with_sdk.py` 展示**对接真实网关**的最小用法（指向你的 gateway 地址）。

---

## 测试

```bash
pytest            # 30 个用例：单次/分片上传、SDK 透明分片+续传、resolver、
                  # PDF/图片预处理、file_id 推理、越权/超限、清理
```

测试用临时 EFS 目录 + 临时 SQLite，vLLM 用假 adapter 注入（`create_app(adapter=...)`），无需真实后端。

---

## 配置项（环境变量，前缀 `INFER_`）

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `INFER_EFS_ROOT` | `/mnt/infer-files` | EFS 挂载根目录 |
| `INFER_DB_URL` | `sqlite:///./infer_files.db` | 元数据库；生产换 Postgres |
| `INFER_MAX_UPLOAD_BYTES` | `524288000` (500MB) | 单文件总上限 |
| `INFER_MAX_PART_BYTES` | `8388608` (8MB) | 分片上传单片上限（须 < 网关 body 限制） |
| `INFER_FILE_TTL_SECONDS` | `86400` (24h) | 文件存活时长 |
| `INFER_ALLOWED_MIME` | pdf/png/jpeg/webp/gif | mime 白名单 |
| `INFER_VLLM_BASE_URL` | `http://vllm-ascend:8000/v1` | vLLM-Ascend 地址 |
| `INFER_VLLM_MODEL` | `Qwen3.5VL-235B` | 模型名 |
| `INFER_PDF_RENDER_DPI` | `144` | PDF 渲染 DPI |
| `INFER_PDF_MAX_PAGES` | `20` | PDF 最大处理页数 |

## MVP 交付清单对照

| # | 交付项 | 实现位置 |
|---|--------|----------|
| 1 | `/v1/files` 上传 | `file_service/app.py`, `service.py` |
| 2 | `/v1/files/{id}` 查询 | `file_service/app.py` |
| 3 | EFS 存储接入 | `storage/efs.py` |
| 4 | 文件元数据表 | `models.py`, `sql/schema.sql`, `repository.py` |
| 5 | File Resolver | `inference_api/resolver.py` |
| 6 | PDF Preprocessor | `inference_api/preprocess/pdf.py` |
| 7 | Image Preprocessor | `inference_api/preprocess/image.py` |
| 8 | vLLM Adapter | `inference_api/vllm_adapter.py` |
| 9 | `file_id` 推理能力 | `inference_api/chat.py`, `app.py` |
| 10 | 文件清理任务 | `cleanup/worker.py`, `scripts/run_cleanup.py` |
| +  | 大文件分片上传（解决 >10MB 拦截） | `file_service/upload_session.py`, `client.py` |
