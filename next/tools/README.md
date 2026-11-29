# 新实现的验证工具

工具只依赖新实现、固件事实和开发库；不导入旧 Chaos 的业务实现。
所有命令从仓库根目录执行。Rust nightly 需要 `rust-src` 及 `thumbv8m.main-none-eabi` 目标。

## 主机与交叉编译

```sh
cargo test --manifest-path next/core/Cargo.toml
cargo test --manifest-path next/platform/Cargo.toml
cargo check --manifest-path next/core/Cargo.toml --target thumbv8m.main-none-eabi
cargo check --manifest-path next/platform/Cargo.toml --target thumbv8m.main-none-eabi
```

## 原固件指令检查

自行提供合法取得的完整 `vela_ap.bin`，不要使用截断包。开发库仅在主机安装：

```sh
python -m pip install -r next/tools/requirements-probe.txt
python next/tools/verify_firmware.py /path/to/vela_ap.bin --output /path/to/native-report.json
```

完整 AP 指纹在脚本中固定；错误文件在执行前拒绝。此工具不刷机、不访问连接的设备。

## 新 Rust ARM ELF 与原固件组合

```sh
cargo rustc --manifest-path next/abi-probe/Cargo.toml --release --target thumbv8m.main-none-eabi -Z build-std=core,compiler_builtins -Z build-std-features=compiler-builtins-mem -- -C link-arg=-Ttext=0x08000000 -C link-arg=--entry=probe_platform -C link-arg=--undefined=probe_blur
python next/tools/verify_arm_probe.py /path/to/vela_ap.bin next/abi-probe/target/thumbv8m.main-none-eabi/release/chaos-next-abi-probe --output /path/to/arm-report.json
```

固件中缺少的 ROM 或设备行为不会替换成固定成功。探针只能验证已调用的接口、目标内存布局及新算法，不能据此声称 UI、GPU 或设备已可用。

## 合成图像预览

```sh
cargo run --release --manifest-path next/core/Cargo.toml --example blur_preview -- /path/to/new-preview.bmp
```

输出文件必须不存在。图像是合成测试素材，不是手环截图。主机耗时不能换算为手环性能。
