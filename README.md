# distill-knowledge-server

多模态文件解析管线服务。解析 PDF、Word、Excel、图片、视频，通过多模态 LLM 生成结构化 Markdown，输出可直接导入 pathy-knowledge-server 的制品。

## 输出格式

- Markdown 文件：包含 `![[MEDIA:code]]` 媒体占位符
- 媒体压缩包：`pathy_media_export.json` + `objects/` 目录结构

## 快速开始

```bash
# 创建虚拟环境
python3 -m venv .venv
source .venv/bin/activate

# 安装依赖
pip install -r requirements.txt

# 启动服务（默认 8000 端口）
python run.py
```

## 环境变量

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `LLM_API_KEY` | LLM API 密钥 | - |
| `LLM_API_BASE` | LLM API 地址 | `https://api.openai.com/v1` |
| `LLM_MODEL` | 模型名称 | `gpt-4o` |
| `DATA_DIR` | 数据存储目录 | `./data` |
| `WHISPER_MODE` | Whisper 模式 (api/local) | `api` |

也可通过 Web 界面的设置页面配置，保存在 `data/settings.json`，优先级高于环境变量。

## 支持的文件类型

- PDF (.pdf)
- Word (.docx)
- Excel (.xlsx)
- 图片 (.png, .jpg, .jpeg, .gif, .webp)
- 视频 (.mp4, .webm, .mov)

## 系统依赖

- ffmpeg（视频音频提取）
- 如使用本地 Whisper：需要 PyTorch + openai-whisper
