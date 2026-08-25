# 漫画翻译 CLI

CLI 接收 ZIP/CBZ 漫画压缩包，只翻译检测结果中的对话气泡文字，并输出保持原目录结构的新压缩包。

处理链路：

1. 安全解包 ZIP/CBZ，拒绝路径穿越、符号链接和重复文件名。
2. 使用 RT-DETR-v2 检测文字和气泡，只保留 `text_bubble`。
3. 日文默认使用本地 Manga OCR ONNX 模型识别。
4. 使用 DeepSeek `deepseek-v4-flash` 翻译为简体中文。
5. 生成文字 mask，使用 AOT（可切换 LaMa 或 MI-GAN）清除原文。
6. 使用现有 Qt 排版与离屏渲染模块写回图片。
7. 原子写入新的 ZIP/CBZ；manifest 支持中断后续跑。

## 安装

项目仍使用主 README 中的源码安装方式：Python 3.12、`uv` 和 `requirements.txt`。

API 密钥只从环境变量读取，不支持命令行参数，避免进入 shell history：

```bash
export DEEPSEEK_API_KEY='your-rotated-key'
```

## 使用

```bash
uv run comic_cli.py input.cbz \
  --output output.zh-CN.cbz \
  --source Japanese \
  --target "Simplified Chinese"
```

默认工作目录为输出文件旁的 `.comic-translate-work/<输出文件名>`。重复同一命令会跳过已经完成的页面。修改输入文件或处理配置后，请指定新的 `--work-dir`。

常用选项：

```text
--font-family NAME       指定中文字体
--inpainter AOT|LaMa|MI-GAN
--gpu                    可用时启用 GPU
--extra-context TEXT     给整页翻译增加上下文
--continue-on-error      单页失败时保留原图并继续
--no-resume              拒绝复用已有工作目录
```

首次真实运行会由上游模型管理器下载检测、OCR 和修复模型。CLI 不会把 API 密钥写入 manifest、输出压缩包或日志。
