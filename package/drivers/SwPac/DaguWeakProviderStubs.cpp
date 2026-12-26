/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* dagu macOS27 build bridge: optional weak imports left undefined by the display-free
 * Stage A candidate link. Strong bridge definitions keep the link moving; the Stage B build must omit/override
 * the real Display module's strong symbols in Stage B. For truly absent optional
 * providers (ath11k wifi stack, native UFS legacy readv) these weak stubs make the
 * earlier weak-import NULL check look present; none is used on the default boot path.
 * They are a build-bringup bridge, not a functional implementation. */
extern "C" {
volatile unsigned int native_external_display_active = 0;
volatile unsigned int native_legacy_panel_off = 0;
volatile unsigned int sheng_system_sleeping = 0;
volatile unsigned int native_legacy_formats[10] = {0};

long native_exit_trace(void) { return -1; }
long native_legacy_direct_snapshot(void) { return -1; }
long native_ufs_store_readv(void) { return -1; }
long nw_wifi_bss_count(void) { return -1; }
long nw_wifi_bss_get(void) { return -1; }
long nw_wifi_connect(void) { return -1; }
long nw_wifi_control_attach(void) { return -1; }
long nw_wifi_control_detach(void) { return -1; }
long nw_wifi_control_receive(void) { return -1; }
long nw_wifi_control_transport_set(void) { return -1; }
long nw_wifi_control_writable(void) { return -1; }
long nw_wifi_disconnect(void) { return -1; }
long nw_wifi_irq_mode(void) { return -1; }
long nw_wifi_irq_pending(void) { return -1; }
long nw_wifi_poll(void) { return -1; }
long nw_wifi_power(void) { return -1; }
long nw_wifi_scan(void) { return -1; }
long nw_wifi_scan_frequencies(void) { return -1; }
long nw_wifi_set_events(void) { return -1; }
long nw_wifi_set_platform(void) { return -1; }
long nw_wifi_start(void) { return -1; }
long nw_wifi_stats(void) { return -1; }
long nw_wifi_status_get(void) { return -1; }
long nw_wifi_step(void) { return -1; }
long nw_wifi_stop(void) { return -1; }
long nw_wifi_tx_packet(void) { return -1; }
long nw_wifi_wait_ms(void) { return -1; }
}

/* Second wave exposed after the first weak providers were added. The IOAcceleratorES
 * names use their Itanium asm labels because the template class comes from IOKit. */
extern "C" {
volatile unsigned long arm64_platform_idle_enter_hook = 0;
volatile unsigned long arm64_platform_idle_resume_hook = 0;
long dagu_hid_button_send(void) { return -1; }
long dagu_sensors_handle_command(void) { return -1; }
long dagu_sensors_probe(void) { return -1; }
long dagu_touch_probe(void) { return -1; }
void native_aks_call_detail(void) {}
void native_aks_per_user_not_found(void) {}
void native_aks_soft_screen_lock(void) {}
long dagu_ioaccel_meta_stub(void) __asm__("__ZN15IOAcceleratorES10gMetaClassE");
long dagu_ioaccel_meta_stub(void) { return 0; }
long dagu_ioaccel_c1_stub(void) __asm__("__ZN15IOAcceleratorESC1EPK11OSMetaClass");
long dagu_ioaccel_c1_stub(void) { return 0; }
long dagu_ioaccel_c2_stub(void) __asm__("__ZN15IOAcceleratorESC2EPK11OSMetaClass");
long dagu_ioaccel_c2_stub(void) { return 0; }
long dagu_ioaccel_d1_stub(void) __asm__("__ZN15IOAcceleratorESD1Ev");
long dagu_ioaccel_d1_stub(void) { return 0; }
long dagu_ioaccel_d2_stub(void) __asm__("__ZN15IOAcceleratorESD2Ev");
long dagu_ioaccel_d2_stub(void) { return 0; }
}
