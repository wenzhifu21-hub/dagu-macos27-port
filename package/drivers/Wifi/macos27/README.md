# dagu macOS 27.3 Wi-Fi userland

This is an **offline build candidate**. It is not installed, loaded or included in the boot image. The kernel can expose a BSD `en0` when linked with the real ath11k library. Native Wi-Fi settings, IPC, association, DHCP, firmware and power management still need device verification.

On a clean macOS worker with Xcode, Python 3 and GNU Make, run these commands from the device checkout. If the kernel workflow already prepared and verified the pinned dependencies, start at the third line. The ath11k builder modifies its kernel checkout in place, so run the source preflight before that overlay.

```sh
python3 scripts/dagu/prepare-ath11k-workspace.py --fetch
python3 scripts/dagu/prepare-ath11k-workspace.py --check
python3 package/drivers/Wifi/macos27/build-supplicant.py --build
python3 package/drivers/Wifi/macos27/build-supplicant.py --verify-only
```

The builder reads the locked [Ath12kWifi source](https://github.com/UniXNU/Ath12kWifi/tree/61c3fac122ccfdc54c4adc70eae93c545918928c) into an isolated directory and uses its original wpa_supplicant 2.12 preparation tool. The `sheng` backend selects `en0` and opens the privileged `org.unixnu.wifi.control` endpoint implemented by `DaguWifiStack.cpp`. The SDK target is `arm64e-apple-macos27.0` for userland. The kernel uses a separate iOS-platform target.

`build/dagu-wifi/macos27/ROOT` contains a disabled launchd job, a locally ad-hoc signed executable, and a fixed `ap_scan=1` configuration. The verifier rejects extra files, symlinks, changed configuration or launch arguments, mismatched Mach-O targets, invalid signatures and missing backend symbols. It never takes credentials or executes that binary. Local code-signature validity does not establish device trust. Keep output private pending licensing and deployment review.
