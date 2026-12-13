# 维护范围

第二代以一次完整备考为验收单位。先用材料不全和带图多问两类样本验证初始化、发题、交卷、中断、改判和导出，再根据真实课程反馈修正。新增规则须对应可复现的失分或协作问题，并补合成回归用例。

保持单课程 SQLite、本地 CLI 和宿主文档读取。每门课程只维护一份离线练习页，用于当轮看卷与评阅。历史记录保存在数据库，个性化复习材料按需生成。暂不维护转换服务、旧库迁移、多人同步或课程门户。

## 发布前检查

1. 在仓库根执行全量测试（PowerShell 用 `$env:PYTHONPATH="src"; python -m unittest discover -s tests -v`，POSIX 用 `PYTHONPATH=src python -m unittest discover -s tests -v`），再从构建的 wheel 验证题面、评阅和断网公式渲染。确认源码目录之外也能读取模板与资源。
2. 公式资源来自 KaTeX 0.16.25 的 npm 分发包。升级时将原包的 `dist/katex.min.js` 和 `LICENSE` 一同放入 `src/exam_prep/vendor/`，许可证命名为 `KaTeX-LICENSE.txt`。同步更新使用约定中的版本号。
3. 备考行为有变化时，先核对 [Skill 入口](../skills/exam-prep/SKILL.md) 和对应参考规程，再核对 README 与 CLI 帮助。用安装副本和 `prep` 在仓库外接续一轮练习，确认无需读取仓库文档。同步后逐文件校验安装副本。
4. 检查待推送的全部提交。排除本地课程、生成页、附件、个人路径和密钥。

[实战评估](field-evaluation.md) 保留设计依据。实际命令见 [使用约定](cli.md)。
