# IL Repair Engine (MIT)

These 7 C# 5 source files (`Edit.cs`, `Engine.cs`, `Expr.cs`, `IL.cs`, `KnownBits.cs`, `Patterns.cs`, `Support.cs`) are copied from [`xob0t/t2d-no-fate-vita`](https://github.com/xob0t/t2d-no-fate-vita) (`tools/downgrade/repairs/`, MIT License, Copyright (c) 2026 xob0t).

Radical's `tools/recovered/build.py` compiles `RecoveredRepairs.exe` from `toolchain.engine`, Radical's driver (`tools/recovered/repairs/*.cs`), and this port's Cecil passes (`recovered/passes/*.cs`). Bundling the MIT engine sources here keeps `rubinite-radical` self-contained without depending on `t2d-no-fate-vita`.
