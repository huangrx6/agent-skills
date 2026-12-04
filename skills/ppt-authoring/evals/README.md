# 成稿对照评测

这组用例检查实际成稿。触发判断和任务处理示例分别维护在 [triggers.json](triggers.json) 和 [evals.json](evals.json)。

## 固定材料

| 用例 | 来源 | 核查内容 |
| --- | --- | --- |
| 投影技术评审 | [离线抄表](fixtures/meter-recovery.md) | 四页，交代先落地后补传、写入成功后的确认、确认丢失后的去重。72 小时上限、80 小时案例和扩大试点的前提要找得到。验收记录需有原生表格。 |
| 运行指标汇报 | [维修调度](fixtures/dispatch-metrics.md) | 三页，呈现两站四周完整序列，保留第 4 周明细和停止扩点的条件。图表和表格都为原生对象，数值可回读。结论反映观察到的差异。 |

## 对照方法

用相同资料、模型、推理档位和交付要求，各跑一次旧版和新版。换一档模型重复。记录实际模型、技能指纹、耗时、编译错误、待处理项、事实遗漏和编辑对象。比较返工时，两版都给相同的修复轮数上限和同类检查证据，每轮留稿。样本增加后再判断下限是否改善。

`run_draft.py` 可用已配置的 Pi CLI 跑首稿。它把指定版本的 `SKILL.md` 拼入同一个提示，关闭模型端工具，用相同的本地编译和检查工具处理结果。这个方法隔离了入口指令对首稿构图和事实的影响。若要测试整个制作流程，另在独立目录用目标宿主分别加载两份完整 skill，记录每一轮产生的真实样页、报告、修订和交付证据。

```bash
python3 evals/run_draft.py --case meter-recovery --revision <git-commit> \
  --model <provider/model> --out /tmp/ppt-baseline
python3 evals/run_draft.py --case meter-recovery --revision worktree \
  --model <provider/model> --out /tmp/ppt-candidate
python3 scripts/web_deck.py /tmp/ppt-candidate/source.html -o /tmp/ppt-candidate/deck.html
python3 scripts/web_delivery.py review /tmp/ppt-candidate/deck.html --out-dir /tmp/ppt-candidate/checks --expect-pages 4
```

两组都使用相同编译器，保留首稿及诊断。用于测可编辑性的试导可以调用 `pptx_hybrid.py`，仍有布局问题的文件按试导稿记录。用 PowerPoint 对象模型、OOXML 或原生对象读回检查指定文字、表格和图表数据，记录实际回读方式。

## 看稿

遮住版本和模型标识，交换两组顺序。按正常放映顺序快速浏览，再在目标尺寸看难页。各项写下判断及对应页号：

1. 开场是否让观众知道要听什么、决定什么。
2. 机制图、图表或主视觉是否把最难懂的关系讲清楚。
3. 正文、图例和关键数据在目标观看尺寸是否能舒适阅读。
4. 强调色、图像、排印和换页节奏是否把注意力放在相应内容上。

保留并列和明显退化的结果。机器检查用于发现具体缺陷。看稿结论用实页举证。记录“首稿合格”和“修订后合格”两个状态。
