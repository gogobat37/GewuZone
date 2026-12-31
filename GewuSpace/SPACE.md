---
schema_version: "gewu.space/v1"
space_version: "1.1.0"
space_id: "sp-ws01-33dad7f5"
space_name: "ws-01"
space_fingerprint: "33dad7f553f8f29b"
default_mount_mode: "rw"
---

# ws-01 · 格物统一工作空间

本空间采用单一同构 `GewuSpace` 骨架（不区分域空间与数据空间），由 `GewuSpace/` 统一收口空间身份总纲、治理策略（`policies/governance.yaml`）、工作舱（`Pod` / 底层受管业务域）程序包台账（`packages/`）、数据卷与数据源目录（`catalog/`）、空间运维操作手册（[space-playbook](skills/space-playbook/SKILL.md)）及空间级运维工具（`tools/`）。

在线装配工作舱涵盖 `GewuForge`（母机工作舱）、`GewuTicket`（协同工单工作舱）、`GewuAudit`（独立审计工作舱）、`GewuResearch`（知识深研工作舱）、`GewuProduct`（产品设计工作舱）与 `GewuCompile`（语义编译工作舱），共享 `packs/` 无状态技能包（含 `semantic-probe` 神经符号微探针）与 `std-ops` 标准算子（含双语句长方差合一版 `md_style`）。
