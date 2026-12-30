# 调研记录（2026-12-22）
来源：网络横评与 GitHub 项目/API 文档检索（ComfyUI、Fooocus、AUTOMATIC1111
Stable Diffusion WebUI、InvokeAI、Draw Things、Krita AI Diffusion）。
开源只学思路与公开 API 形状，许可证合规，不抄任何一家代码。

## 逐家抽的优点 → 落地
- ComfyUI（GPL-3.0）：节点图把每一步显式化（Checkpoint→CLIP 编码→KSampler→
  VAE 解码→Save）、工作流 JSON 可保存/分享、异步队列、只重跑变化部分、
  API 格式 JSON + POST /prompt + /history + /view、/queue 健康检查
  → 本软件节点模型/类型化端口/拓扑执行/JSON 导入导出直接按此思路；
  to_comfy_api 转标准 API 节点图并真提交。没做：增量缓存重跑（v1 全量执行，
  占位模式无所谓，真端点由 ComfyUI 自己缓存）、自定义节点生态/Manager。
- Fooocus（GPL-3.0）：强默认、零调参、风格预设、质量/速度档位把复杂参数藏起来
  → 参数预设（快速预览/均衡/高清精细/动漫/竖屏壁纸）一键套尺寸/步数/CFG/采样器，
  风格节点自动拼提示词后缀；新手套预设，老手改节点。没做：自动提示词扩写
  （需语言模型，v1 不假装有）。
- AUTOMATIC1111 SD WebUI（AGPL-3.0）：参数全而显式（采样器/CFG/种子/尺寸）、
  txt2img/img2img/局部重绘/放大、LoRA 语法、--api 后 /sdapi/v1/txt2img 返回
  base64 图片、扩展生态最大 → 采样器节点参数对齐这套、to_sdwebui_payload
  含 <lora:name:strength> 语法与采样器名映射、submit_sdwebui 真调用落盘。
  没做：扩展系统、X/Y 参数网格图（路线图考虑）。
- InvokeAI（Apache-2.0）：统一画布图层、画廊保留每张图的提示词与设置可复现、
  可视化工作流、安装友好 → 每张出图写元数据 sidecar（提示词/种子/完整工作流），
  gallery 命令/GUI 回看并可按种子复现。没做：图层画布/蒙版编辑（v1.2 方向）。
- Draw Things（GPL-3.0，Apple 平台）：完全离线本地生成、无账号、本地画廊与
  设置保留、无限画布 → 本软件默认全本地、无账号无云、占位模式离线可跑通管线。
  没做：Apple 平台原生推理/LoRA 训练（超出纯标准库范围，诚实不做）。
- Krita AI Diffusion（GPL-3.0）：在绘画软件里选区生成/扩图、草图与参考图引导
  （ControlNet/IP-Adapter）、后端走本地 ComfyUI → 借鉴「前端轻、后端接本地
  ComfyUI」的分工，本软件即轻前端。没做：选区/蒙版/手绘引导（需画布编辑器，
  v1.2 图生图+ControlNet 节点再补）。

## 没做什么及理由
- 不内置/不下载模型与推理引擎：模型数 GB 且各有许可证，纯标准库也跑不动扩散；
  改为对接用户本地 ComfyUI/SD WebUI，无端点时占位图验证管线并明确标注。
- 不做云端出图/账号/会员/广告：与小狗系列原则冲突，也避免提示词外发。
- 不抄各家 UI 与代码：只学节点图、预设、画廊元数据等思路与公开 API 形状。

## v1.1.0 轮换调研（2026-12-22，网络 + GitHub）
只学思路、自写实现、守许可证；无广告/会员。逐家如下：
- ComfyUI（GPL-3.0，docs.comfy.org what's-new / 官方博客）：模板按任务分组、
  载入即跑、模板缺模型时先列清单；Job History 跟踪多个运行中工作流；
  队列/历史面板、/prompt+/history+/view 批量提交。→ 落地：自写 8 个工作流
  模板库一键载入（载入自检校验）、批量队列逐个提交 ComfyUI。没做：模板自动
  下载模型/示例输入（不下载模型是本软件原则）、Partner 节点/云端、画布对齐吸附。
- InvokeAI（Apache-2.0，v7.0/7.0.1 发布说明）：工作流库浏览、Queue Recall
  从队列回溯参数、seed modes、保存自定义比例、画廊语义搜索、wildcard 管理。
  → 落地：出图历史（种子/参数/工作流快照）一键回溯 restore、种子模式
  fixed/increment/decrement/random、尺寸预设+比例计算。没做：语义搜索/
  Image Map、图层画布、For 循环节点、项目/多用户。
- Fooocus（GPL-3.0，LTS 只修 bug）：强默认、风格预设、质量档位、--repeat
  重复生成。→ 落地：模板自带强默认参数、词库一键拼词（自写词条）、队列
  多提示词重复跑。没做：离线 GPT-2 提示词扩写、图生图 vary/inpaint。
- AUTOMATIC1111 SD WebUI（AGPL-3.0，GitHub README）：Styles 保存提示词片段
  下拉套用、Prompt Matrix、X/Y/Z 参数网格、种子复现/variations。→ 落地：
  正/负向词库分类搜索+去重拼入、批量队列=提示词矩阵的轻量版、种子序列。
  没做：X/Y/Z 网格图、扩展生态、CLIP interrogator。
- SwarmUI（MIT）：Generate 表单+比例选择+预设、Grid Generator 参数扫掠、
  多 GPU 队列。→ 落地：尺寸预设下拉+比例计算、队列统计/移动/清除。
  没做：多 GPU 调度、参数网格对比图（路线图）。
- Krita AI Diffusion（GPL-3.0，GitHub）：Job Queue 可取消、History 回看
  以往生成与提示词、强默认风格预设、后端接本地 ComfyUI。→ 落地：队列
  pending/running/done/failed 状态+失败如实记录、历史收藏/搜索/删除。
  没做：选区/蒙版/ControlNet（v1.2 方向）、运行中取消（占位/提交为同步
  执行，无真端点长任务可取消）。
- ComfyUI-Workflow-Studio / comfyui-PromptHistory（GitHub 社区插件）：
  批量跨提示词生成、种子 randomize/lock、提示词历史 JSON 持久化去重、
  多选批量排队、最近批次重跑。→ 落地：队列/历史 JSON 持久化（重启不丢）、
  离线排队记录、端点不可达保持 pending。没做：语义搜图、AI 写提示词。

## v1.2.0 轮换调研（2026-12-23 早轮，网络 + GitHub）
只学思路、自写实现、守许可证；无广告/会员。逐家如下：
- ComfyUI（GPL-3.0，2026-12 仍高频发版）：img2img=LoadImage→VAEEncode→
  KSampler 且 denoise<1（0.5~0.7 保构图）；局部重绘 VAEEncodeForInpaint+
  蒙版；ControlNet=ControlNetLoader+控制图→ApplyControlNetAdvanced
  （strength/start/end 百分比）改写正/负 conditioning。→ 落地：新增
  「输入图片」「ControlNet 控制」节点、采样器 image 输入、to_comfy_api
  真生成上述节点链。没做：预处理器模型本体、IP-Adapter、视频/3D 节点。
- InvokeAI（Apache-2.0，v7.0 2026-12-06）：统一画布图层/蒙版局部重绘。
  → 落地：蒙版节点版（mask_path，占位只混亮处）。没做：图层画布手绘。
- Fooocus（GPL-3.0，LTS 只修 bug）：图生图 vary/inpaint 强默认、
  ControlNet 拖图选模式。→ 落地：`img2img` CLI 一条命令建图、模板库
  加「图生图重绘」「ControlNet线稿」。没做：自动提示词扩写。
- AUTOMATIC1111 / Forge（AGPL-3.0）：denoising_strength、inpaint mask、
  ControlNet alwayson_scripts。→ 落地：SD 切 /sdapi/v1/img2img +
  controlnet args。没做：X/Y/Z 网格、扩展生态。
- Krita AI Diffusion（GPL-3.0）：选区生成/参考图引导、后端接本地
  ComfyUI。→ 同上轻前端。没做：选区手绘、扩图画布。
- SwarmUI（MIT）：Grid Generator 参数扫掠。→ 本轮没做，记路线图。
- Draw Things（GPL-3.0）：离线本地。→ 维持全本地；占位预览明确标注。

## v1.3.0 轮换调研（2026-12-23 晚轮，网络 + GitHub 真实搜索 7 组）
只学思路/语法形状、自写实现、守许可证；无广告/会员。逐家如下：
- ComfyUI（GPL-3.0，docs.comfy.org Subgraph 页 + 2026 教程/横评）：子图打包、
  分组、Reroute、App Mode；Bypass（Ctrl+B 同类型直通跳过）vs Mute（Ctrl+M
  整节点不跑、下游缺输入校验报错）、Partial Execution。→ 落地：节点状态
  normal/bypass/mute（风格/LoRA/ControlNet/放大可旁路直通，静音缺输入报错），
  状态随 JSON 保存、占位/ComfyUI/SD 三路都走有效图。没做：子图/分组框/
  Reroute/App Mode（GUI 画布大改，记路线图）。
- InvokeAI（Apache-2.0，官方 Prompting Guide + v6.10 发布说明）：Dynamic
  Prompts 与 wildcards、Prompt Templates（{prompt} 占位、套用不改原文）、
  Workflow Tags 标签过滤、Prompt Template 节点、权重快捷键。→ 落地：动态
  提示词展开（组合/随机两种模式）、工作流 tags + 模板标签检索。
  没做：权重快捷键（无富文本编辑器）、语义搜索、图层画布。
- AUTOMATIC1111 + sd-dynamic-prompts 扩展（AGPL-3.0/MIT，GitHub Wiki 与
  扩展 README）：{a|b|c} 内联选项、{2$$a|b|c}/{1-3$$…} 组合选取、
  __wildcard__ 文件通配（# 注释、去重）、combinatorial 全组合 + Max
  Generations 防爆量、X/Y Plot 参数网格对照。→ 落地：自写解析器支持上述
  语法（嵌套、循环引用拦截、组合上限报错）、wildcard 目录 txt、参数网格。
  没做：wildcard glob 递归匹配、扩展生态。
- SwarmUI（MIT，GitHub/横评）：Generate 表单 + Comfy 工作流页、Grid
  Generator 固定种子扫一个参数做对照。→ 落地：grid 命令扫 seed/steps/cfg/
  denoise/采样器/调度器/风格/尺寸/提示词两轴，出对照拼图+HTML/JSON 表，
  或 --queue 入队接真端点跑。没做：多 GPU 队列、视频。
- Midjourney（闭源，只学公开语法形状）：排列提示词 {奶油风,原木风} 拆多条、
  --repeat 重复跑、执行前显示总条数确认防爆量。→ 落地：{a,b,c} 排列语法
  兼容、展开先报条数、超上限拦截。没做：云端/会员（原则不做）。
- Krita AI Diffusion（GPL-3.0，GitHub README + 2.0 发布说明）：Job Queue
  可取消、History 收藏/搜索/过滤/排序、Shift+点击批量入队。→ 落地：队列
  queue-cancel/queue-retry、历史搜索扩到负向词/风格/模型/来源。
  没做：选区手绘/扩图画布、实时绘画。
- Stability Matrix（AGPL-3.0，GitHub）：一键装各家 UI、Inference 元数据
  拖放恢复状态、工作区项目文件。→ 落地：维持元数据 sidecar+历史回溯路线，
  标签让工作流文件可检索。没做：一键安装器/包管理（超出范围）。
- Fooocus（GPL-3.0，LTS）/ Forge·reForge（AGPL-3.0）/ SD.Next / Draw Things
  （GPL-3.0）/ Easy Diffusion / 即梦·可灵·通义万相（闭源横评）：强默认与
  风格预设、A1111 式参数页、离线本地、多变体批量。→ 本轮只确认方向：
  预设/模板/队列已覆盖，批量变体由动态展开+网格补齐；不做云端积分/会员。
