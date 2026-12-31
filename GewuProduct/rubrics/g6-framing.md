# G08–G11 门禁审阅标准单：模块、页面锚点与数据契约静态编译核验

1. **静态锚点与数据契约编译优先**（免重度文字空想盲审）：
   - `SPEC` 与 `GRP` 结构完备、零 `待补充` 占位词，纳入的 `requirement_ids` 全部 `status=confirmed` 且非 `deferred`/`declined`；
   - `PG` 核心核验 **`REQ -> PG#anchor -> CMP` 唯一语义锚点静态闭合**与 9 节 `DESIGN.md` 生效主题 `THM` 绑定（具体加载态、空态与交互流转直接合流至 `G12` 离线双视口 HTML 原型 DOM 探针实测）；
   - `DAT` 核心核验**主键外键闭合、字段类型合法、状态枚举与 `REQ` 状态机一致**及可执行 JSON Schema 契约完整性，未夹带未经 `G07` `DEC-*.md` 拍板的越权架构假设。
2. **免画原型直交模式专项挑战**：默认 `delivery_mode: prototype`；若选 `direct`，须具备受控 `delivery_reason` 并由独立于创建人的具名审阅者挑战置 `direct_challenge_status: pass` 且指纹对齐。
