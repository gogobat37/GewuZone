# G08–G11 门禁审阅标准单：规格包范围防空壳、认知边界核验、设计系统选型与直交挑战

1. **交付范围实质完备、需求定案校验且无越界假设**：`SPEC` 与 `GRP` 按 `> [!abstract]` 摘要、分条交付闭环/不做边界与工程核对表结构化撰写且行文顺畅易读，明确 `owner_group` 与 `archetype`，零「待补充」占位词，**严禁手写将来时态或动态成员列表**；纳入的 `requirement_ids` 全部处于 `status=confirmed` 定案态且 `decision` 非 `deferred`/`declined`（由 `rules.star` `gate_g12` 硬校验），未夹带未经 `G07` 裁决的不可逆架构或迁移假设（进入 `G12` 原型探索的可逆体验假设须显式标注 `[推断：...]`）。
2. **9 节 `DESIGN.md` 主题选型与绑定**：界面类规格已基于 9 节 `DESIGN.md` 视觉设计规范建立候选 `THM`（可选内置 `templates/design-md/` 母版或通过 `put --attach design_md=...` 挂载外部 `DESIGN.md` 设计文档）与复用 `CMP`，并在 `SPEC.theme_id`（或 `member_ids`）显式声明生效主题。
3. **免画原型独立专项挑战**：默认 `delivery_mode: prototype`；若选 `direct`，`delivery_reason` 符合受控格式，且已由独立于创建人的具名审阅者挑战核验置 `direct_challenge_status: pass`、`direct_challenge_by` 并绑定当前 `direct_challenge_sha256 == body_sha256`。
