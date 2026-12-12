"""UI mixin for background/manual auto-update checks, confirmation prompt, and download progress modal."""

from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from ObyG.core.updater import (
    UpdateCancelledError,
    UpdateCheckResult,
    UpdateError,
    UpdateIntegrityError,
    UpdateManifest,
    check_for_update,
    cleanup_stale_installers,
    download_update_file,
    ensure_directory_writable,
    get_installer_download_path,
    get_local_build_identity,
    is_frozen_executable,
    launch_windows_installer,
)
from ObyG.ui.theme import (
    BG_MAIN,
    BG_PANEL,
    BORDER,
    BTN_HOVER,
    BTN_IDLE,
    BTN_PRIMARY,
    CORNER,
    CORNER_PANEL,
    FONT_CAPTION,
    FONT_SECTION,
    TEXT_MAIN,
    TEXT_MUTED,
)


class UpdaterUiMixin:
    """Mixin handling auto-update UI prompts, progress dialog, and active-work guards."""

    def _can_run_update(self) -> tuple[bool, str]:
        if getattr(self, "is_downloading_update", False):
            return False, "Đang tải bản cập nhật, vui lòng chờ."
        if getattr(self, "is_running", False):
            return False, "Vui lòng hoàn tất hoặc dừng quá trình OCR trước khi cập nhật."
        if getattr(self, "is_translating", False):
            return False, "Vui lòng chờ quá trình dịch hoàn tất trước khi cập nhật."
        if getattr(self, "is_reocr_running", False):
            return False, "Vui lòng chờ quá trình Re-OCR hoàn tất trước khi cập nhật."
        if getattr(self, "is_edit_mode", False):
            return False, "Vui lòng lưu/thoát khỏi Edit Mode trước khi cập nhật để tránh mất dữ liệu."
        return True, ""

    def _set_check_update_button_state(self, checking: bool, manual: bool) -> None:
        btn = getattr(self, "btn_check_update", None)
        if btn is None:
            return
        try:
            if checking and manual:
                btn.configure(state="disabled", text="Đang kiểm tra...")
            else:
                btn.configure(state="normal", text="↻ Cập nhật")
        except (tk.TclError, AttributeError):
            pass

    def check_updates_async(self, manual: bool = False) -> None:
        if not manual and not is_frozen_executable():
            return
        if is_frozen_executable() and get_local_build_identity().build_sha.lower() == "dev":
            if manual:
                messagebox.showinfo(
                    "Cập nhật ObyG",
                    "Bản ObyG này là bản build cục bộ (dev), đã tắt tự cập nhật từ GitHub để tránh ghi đè.",
                )
            return
        if getattr(self, "is_checking_update", False) or getattr(self, "is_downloading_update", False):
            return

        if manual:
            can_update, reason = self._can_run_update()
            if not can_update:
                messagebox.showwarning("Cập nhật ObyG", reason)
                return

        self.is_checking_update = True
        self._set_check_update_button_state(True, manual=manual)

        def _worker() -> None:
            result = check_for_update()

            def _on_ui() -> None:
                self.is_checking_update = False
                self._set_check_update_button_state(False, manual=manual)
                self._handle_update_check_result(result, manual=manual)

            if hasattr(self, "after"):
                self.after(0, _on_ui)

        threading.Thread(target=_worker, daemon=True).start()

    def _handle_update_check_result(self, result: UpdateCheckResult, manual: bool) -> None:
        if result.status == "unsupported_in_dev":
            if manual:
                messagebox.showinfo(
                    "Cập nhật ObyG",
                    f"Bạn đang chạy từ mã nguồn (build: {result.local_build.build_sha}).\n\n"
                    "Tính năng tự cập nhật chỉ áp dụng cho bản đóng gói ObyG.\n"
                    "Vui lòng dùng 'git pull' để cập nhật mã nguồn.",
                )
            return

        if result.status == "error":
            if manual:
                messagebox.showerror(
                    "Kiểm tra cập nhật thất bại",
                    result.error_message or "Không thể kết nối tới GitHub Releases.",
                )
            return

        if result.status == "up_to_date":
            if manual:
                messagebox.showinfo(
                    "Cập nhật ObyG",
                    f"Bạn đang dùng phiên bản mới nhất ({result.local_build.version} - {result.local_build.build_sha}).",
                )
            return

        if result.status == "update_available" and result.remote_manifest is not None:
            can_update, reason = self._can_run_update()
            if not can_update:
                if manual:
                    messagebox.showwarning("Cập nhật ObyG", reason)
                return
            self._show_update_prompt(result)

    def _show_update_prompt(self, result: UpdateCheckResult) -> None:
        manifest = result.remote_manifest
        if manifest is None:
            return
        notes_line = f"\nGhi chú: {manifest.release_notes}" if manifest.release_notes else ""
        built_line = f"\nThời điểm build: {manifest.built_at}" if manifest.built_at else ""
        msg = (
            f"Đã có phiên bản ObyG mới trên GitHub!\n\n"
            f"• Bản hiện tại: {result.local_build.version} ({result.local_build.build_sha})\n"
            f"• Bản mới nhất: {manifest.version} ({manifest.build_sha})"
            f"{built_line}"
            f"{notes_line}\n\n"
            "Chọn 'Yes' để Cập nhật ngay hoặc 'No' để Để sau."
        )
        if messagebox.askyesno("Có bản cập nhật mới", msg):
            self._start_update_download(manifest)

    def _start_update_download(self, manifest: UpdateManifest) -> None:
        can_update, reason = self._can_run_update()
        if not can_update:
            messagebox.showwarning("Cập nhật ObyG", reason)
            return

        installer_path = get_installer_download_path(manifest)
        try:
            ensure_directory_writable(installer_path.parent)
        except UpdateError as exc:
            messagebox.showerror("Không thể cập nhật", str(exc))
            return
        cleanup_stale_installers(keep_path=installer_path)

        self.is_downloading_update = True
        cancel_event = threading.Event()

        modal = ctk.CTkToplevel(self)
        modal.title("Đang cập nhật ObyG")
        modal.geometry("420x165")
        modal.resizable(False, False)
        modal.configure(fg_color=BG_MAIN)
        modal.transient(self)
        modal.grab_set()

        panel = ctk.CTkFrame(modal, fg_color=BG_PANEL, corner_radius=CORNER_PANEL, border_width=1, border_color=BORDER)
        panel.pack(expand=True, fill="both", padx=12, pady=12)

        lbl_title = ctk.CTkLabel(
            panel,
            text=f"Đang tải bản cập nhật ({manifest.build_sha})...",
            font=FONT_SECTION,
            text_color=TEXT_MAIN,
        )
        lbl_title.pack(anchor="w", padx=16, pady=(14, 8))

        progress_bar = ctk.CTkProgressBar(panel, height=10, corner_radius=CORNER, fg_color=BG_MAIN, progress_color=BTN_PRIMARY)
        progress_bar.pack(fill="x", padx=16, pady=(0, 8))
        progress_bar.set(0)

        lbl_detail = ctk.CTkLabel(panel, text="Đang kết nối...", font=FONT_CAPTION, text_color=TEXT_MUTED)
        lbl_detail.pack(anchor="w", padx=16, pady=(0, 10))

        def _on_cancel() -> None:
            cancel_event.set()
            btn_cancel.configure(state="disabled", text="Đang hủy...")

        btn_cancel = ctk.CTkButton(
            panel,
            text="Hủy",
            width=80,
            height=28,
            corner_radius=CORNER,
            fg_color=BTN_IDLE,
            hover_color=BTN_HOVER,
            text_color=TEXT_MAIN,
            font=FONT_CAPTION,
            command=_on_cancel,
        )
        btn_cancel.pack(anchor="e", padx=15, pady=(0, 10))
        modal.protocol("WM_DELETE_WINDOW", _on_cancel)

        def _close_modal() -> None:
            try:
                if modal.winfo_exists():
                    modal.grab_release()
                    modal.destroy()
            except (tk.TclError, AttributeError):
                pass

        last_progress_ts = 0.0

        def _on_progress(downloaded: int, total: int) -> None:
            nonlocal last_progress_ts
            now = time.monotonic()
            is_edge = downloaded <= 0 or (total > 0 and downloaded >= total)
            if not is_edge and (now - last_progress_ts) < 0.05:
                return
            last_progress_ts = now

            def _update_ui() -> None:
                if not modal.winfo_exists():
                    return
                mb_done = downloaded / (1024 * 1024)
                if total > 0:
                    ratio = min(1.0, max(0.0, downloaded / float(total)))
                    mb_total = total / (1024 * 1024)
                    progress_bar.set(ratio)
                    lbl_detail.configure(text=f"{int(round(ratio * 100))}% — {mb_done:.1f} / {mb_total:.1f} MB")
                else:
                    lbl_detail.configure(text=f"Đã tải {mb_done:.1f} MB...")

            if hasattr(self, "after"):
                self.after(0, _update_ui)

        def _download_worker() -> None:
            err: Exception | None = None
            try:
                download_update_file(
                    url=manifest.download_url,
                    dest_path=installer_path,
                    expected_sha256=manifest.sha256,
                    on_progress=_on_progress,
                    cancel_event=cancel_event,
                )
            except Exception as exc:
                err = exc

            def _finish_ui() -> None:
                self.is_downloading_update = False
                _close_modal()
                if isinstance(err, UpdateCancelledError):
                    return
                if err is not None:
                    title = "Lỗi xác thực tệp" if isinstance(err, UpdateIntegrityError) else "Cập nhật thất bại"
                    messagebox.showerror(title, str(err))
                    return
                try:
                    launch_windows_installer(installer_path, silent=True, expected_sha256=manifest.sha256)
                    self.destroy()
                except UpdateCancelledError:
                    return
                except Exception as exc:
                    messagebox.showerror("Cập nhật thất bại", f"Không thể khởi chạy bộ cài cập nhật: {exc}")

            if hasattr(self, "after"):
                self.after(0, _finish_ui)

        threading.Thread(target=_download_worker, daemon=True).start()
