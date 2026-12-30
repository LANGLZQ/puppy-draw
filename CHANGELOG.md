# 更新记录

## v1.3.0（2026-12-23）
- 动态提示词展开：{a|b|c} 选项、{a,b,c} 排列、{2$$a|b|c}/{1-2$$…} 组合
  选取、__光线__/__light__ 通配符（内置词库分类 + wildcard 目录 txt），
  可嵌套；combinatorial 全组合（超上限拦截防爆量）/ random 按种子确定性
  抽样去重；expand 命令可直接入队，queue-add --expand 先展开再排队
- 参数网格对比：grid 扫两轴（seed/steps/cfg/denoise/采样器/调度器/风格/
  尺寸/提示词），占位出对照拼图 grid-contact.png + grid.html/json 对照表
  （明示占位图只随提示词/种子变、参数差异需真端点），--queue 变体入队
  接 ComfyUI/SD WebUI 真跑对照；变体深拷贝不改原图、逐个校验、上限 64
- 节点旁路/静音：normal/bypass/mute 状态随 JSON 保存（旧 JSON 兼容）；
  风格/LoRA/ControlNet/放大可旁路直通（临时关不用拆线），静音节点不执行、
  下游缺必需输入校验报错；占位执行/ComfyUI 转换/SD 载荷/提示词解析统一
  走有效图，元数据保留原图状态；node-mode 命令 + GUI 状态按钮/灰显虚线
- 工作流标签：tags 随 JSON 保存、tags 命令增删、模板带标签可 --search 检索
- 队列管理：queue-cancel 取消待执行、queue-retry 失败重置重跑；历史搜索
  扩到负向词/风格/模型/来源；run 接真端点（comfy/sdwebui）也记历史
- 自检修复：保存文件名加随机后缀防同秒同种子/网格变体重名覆盖；ComfyUI
  放大只串采样器下游链；GUI 标题版本号跟随 VERSION、补图生图/ControlNet
  节点摘要
- 测试 34→50 个全过；无广告无会员。短板：未在真 GPU 端点验证、占位网格
  看不出步数/CFG 差异、GUI 无子图/分组/缩放、安卓未启动

## v1.2.0（2026-12-23）
- 图生图：新增「输入图片」节点（path+可选 mask_path），采样器新增
  image 输入（接图后 latent 可省），denoise 控制重绘强度；`img2img`
  CLI 一条命令建图，模板库扩至 10 个（+图生图重绘/ControlNet线稿）
- ControlNet：新增「ControlNet 控制」节点（模型/强度 0~2/start-end
  百分比/预处理器 canny/depth/openpose/lineart/scribble/softedge/tile/
  none），正向链可串联，参数非法校验拦截
- 真端点转换：ComfyUI 生成 LoadImage→VAEEncode（带蒙版
  LoadImageMask→VAEEncodeForInpaint）+ControlNetLoader→
  ControlNetApplyAdvanced；SD WebUI 自动切 /sdapi/v1/img2img
  （init_images/denoising_strength/mask）+ControlNet alwayson_scripts
- 占位模式真解码输入图：纯标准库 PNG（8/16 位、五种过滤、调色板/
  alpha 合成；交织如实报错）/PPM（P2/P3/P5/P6）/BMP（8/24/32 位），
  按 denoise 混合预览、蒙版只混亮处；JPEG 如实报错并指路；
  元数据记录 img2img/denoise/蒙版/ControlNet
- 测试 25→34 个全过；无广告无会员。短板：未在真 GPU 端点验证、
  预处理器模型不内置、GUI 无手绘蒙版、安卓未启动

## v1.0.0
- 节点工作流：9 种节点（提示词/负向/风格/模型/LoRA/尺寸/采样/放大/保存），
  类型化端口连线校验（类型不匹配/端口占用/成环拒绝）、参数范围校验、拓扑执行
- 参数预设（快速预览/均衡/高清精细/动漫/竖屏壁纸）+ 7 种风格预设后缀
- 工作流 JSON 导入导出（自有格式，含节点位置与参数）
- 对接本地端点：ComfyUI（/queue 健康检查、转 API 格式、POST /prompt 提交、
  /history+/view 下载）与 SD WebUI（/sdapi/v1/sd-models 检查、txt2img 出图落盘）
- 无端点占位管线：纯标准库 PNG/PPM/BMP、确定性占位图、最近邻放大、
  元数据 sidecar（placeholder=true）+ 画廊回看
- tkinter GUI：节点画布拖拽、连线模式、参数面板、预设、导入导出、预览、状态提示
- CLI 全套；无广告无会员。路线：v1.1 队列进度 → v1.2 图生图/ControlNet → v1.3 安卓

## v1.1.0
- 工作流模板库：8 个自写模板（文生图基础/动漫竖屏/写实横屏/水彩插画/像素
  图标/国风壁纸/LoRA串联/高清放大）一键载入，载入自检校验（templates/template）
- 批量队列：多提示词持久化离线排队（~/.puppy-draw/queue.json），种子模式
  fixed/increment/decrement/random，逐个执行占位/ComfyUI/SD WebUI，状态
  pending/running/done/failed、移动/移除/清除/统计；端点不可达整批保持
  pending 如实报错（queue-add/list/run/move/remove/clear）
- 出图历史与参数回溯：每次 run/queue-run 记种子/参数/工作流快照/产物到
  history.json，可搜索/收藏/删除/一键回溯复用，画廊 sidecar 可导入去重
  （history/history-restore/history-favorite/history-delete/history-import）
- 提示词/负向词库：自写分类词条（主体/场景/光线/构图/质量/氛围 + 通用/
  人体/画面），搜索与去重拼入（prompts --search/--apply --pick）
- 尺寸预设与比例计算：10 个尺寸预设、任意比例+长边算尺寸并对齐 8 倍数
  （sizes/size，seeds 种子序列预览）
- GUI：侧栏分组（模板与尺寸/尺寸预设/词库/批量队列与历史）同色系，
  载入模板/应用尺寸/拼词/入队/跑队列/回溯最近历史均可点；占位出图记历史
- 保留 v1.0 节点工作流与 ComfyUI/SD WebUI 对接不变；无广告无会员
