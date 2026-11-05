计算分两级：
- 几何优化与频率：PBE0-D4/def2-SVP，金属用小核赝势吸收标量相对论效应，SMD(水)。几何和振动对方法不敏感，用较便宜的级别。
- 单点能：双杂化泛函 revDSD-PBEP86-D4/2021，全电子 ZORA 相对论，ma-ZORA-def2-TZVPP / SARC-ZORA-TZVPP，SMD(水)。它在我们以 DLPNO-CCSD(T) 为参考的基准测试中误差最小。

自由能 = 单点能 + 298.15 K 的热校正，再做 1 M 和纯水的标准态修正。

本体系与标准方案的差别：{{system.deviations_text}}

请点击"开始计算"。
