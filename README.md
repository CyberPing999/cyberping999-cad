# Ping999+ CAD 绘图助手

在 Codex 里用中文描述图形、附上参考图或提出改图要求。确认尺寸后，生成可编辑的二维 CAD 图纸，按需导出 DWG、DXF 和 PDF 预览。

**第一次试用**　可把这句话发给已安装本技能的 Codex。

> $ping999-cad 画一块 120 × 60 mm 的矩形板，四角直角，正中心开一个直径 20 mm 的圆孔。请标出板长、板宽、孔径和孔中心位置，保留可编辑的尺寸关联，输出 DWG 和 PDF。

需要改孔径时，继续发一条消息。

> 只把中心孔直径从 20 改到 24 毫米，孔心位置和外轮廓不动。另存为 V02，保留原图，核对尺寸是否跟着更新。

## 适用范围

| 任务 | 做法 |
| --- | --- |
| 参考图或草图 | 提取可读尺寸。缺少关键条件时先核对，不凭照片比例猜实长。 |
| 新绘二维图 | 按真实尺寸组织可编辑图元和标注，独立控制出图比例。 |
| 修改既有 DWG | 先检查对象与布局。能处理的局部修改另存副本，不支持的对象须单独说明。 |
| 检查与交付 | 重新读取成品，检查几何、文字、尺寸及关联。复杂对象、外部参照和实际打印需另行核验。 |

DWG 读写支持 R2010、R2013 和 R2018 系列，默认 R2018。项目包含 Python 和 JavaScript 脚本，需由允许执行脚本的宿主使用。运行本地 DWG 转换不需要桌面 CAD。对话和图片理解由宿主提供。正式施工、加工前仍需专业复核。

## 在本地 Codex 中使用

1. 解压下载的项目，找到直接包含 `SKILL.md`、`scripts`、`references`、`agents` 和 `assets` 的文件夹。把这一层命名为 `ping999-cad`。
2. 把整个文件夹放在用户主目录的 `.agents/skills/` 下。Windows 示例为 `%USERPROFILE%\.agents\skills\ping999-cad\SKILL.md`。只给某个项目使用时，也可以放在该项目的 `.agents/skills/` 里。两处选一处，已有同名版本请先备份。
3. 准备 Python 和 Node.js。打开新会话后，输入 `$ping999-cad` 选择本技能。若没显示，检查文件夹是否套了两层，再重启 Codex。

不熟悉安装操作时，可以在解压目录打开 Codex，发送下面这段话。

> 请检查这份项目里的 README 和 SKILL.md，确认用户目录有没有同名技能。没有时为当前用户安装这份本地副本，使用独立 Python 环境准备依赖并告诉我环境位置。保留已有版本和偏好，不要覆盖已有安装。最后用合成图测试 DWG 读写和标注关联，只需报告结果。

[Codex 技能目录说明](https://developers.openai.com/codex/skills/) · [绘图接口示例](references/drawing.md) · [维护与经验记录](references/maintenance.md)

## 运行环境

- 建议 Python 3.12，DWG 需要 Node.js 22.13 或更高版本。内置 DWG 组件无需另装 npm 包。
- 在要运行绘图脚本的 Python 环境中，于项目根目录运行 `python -m pip install -r requirements.txt`。生成 PDF 或 PNG 时再运行 `python -m pip install -r requirements-preview.txt`。
- 显示中文需要可用的中文字体。来图中引用的字体可能与预览机不同。预览有差异时先核对字体，再检查文字位置。

以下检查使用临时合成图，不需要客户文件。

```sh
python scripts/dwg_export.py
python scripts/cad_memory.py --all-versions
python scripts/test_dim_assoc.py
python scripts/test_native.py
```

内置检查覆盖三种目标版本的 DWG 回读、部分原生对象改图与尺寸关联。实际图纸还需对照客户要求逐项验收。

## 维护与隐私

- 图纸、附件、订单脚本和生成物放在仓库外。网页上传时请逐项核对待上传内容。
- `references/experience.json` 只保存默认偏好和校验类别。升级本地副本前先备份它，不要把客户资料写进去。
- 这份仓库是导出时的快照。维护 GitHub、更新本地安装和更新云端副本是独立操作。项目没有配置自动推送或自动拉取。

## 第三方组件

- 随附 [acad-ts 3.10.0](https://github.com/node-projects/acad-ts/releases/tag/3.10.0) 的 DWG 组件，保留了[该组件的 MIT 许可及版权声明](scripts/vendor/LICENSE-acad-ts.txt)。
- [ezdxf](https://pypi.org/project/ezdxf/1.4.5/)、[Pillow](https://pypi.org/project/pillow/) 和 [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html) 由使用者按需安装，仓库未打包这些库。PyMuPDF 提供 AGPL 和商业许可，分发或商业集成前请核对适用条款。
- 仓库尚未为项目自有部分指定开源许可证。第三方许可说明只适用于相应组件。
