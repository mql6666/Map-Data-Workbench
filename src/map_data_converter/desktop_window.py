# -*- coding: utf-8 -*-
from __future__ import annotations

import logging
import sys
from pathlib import Path
from urllib.parse import urlsplit

from PyQt5 import QtCore, QtWidgets

from .desktop_api import check_health, normalize_base_url
from .desktop_shared import (
    DESKTOP_STYLESHEET,
    TAB_DESCRIPTIONS,
    WorkerThread,
    apply_button_roles,
    configure_qt_runtime,
    resolve_python_executable,
)
from .desktop_data_tabs import DataManagementTab, LogManagementTab
from .desktop_tile_tabs import MapMergeTab, ServicePublishTab, TileCompressionTab, TileSliceTab, TileTab
from .desktop_vector_tabs import VectorTab
from .logging_utils import configure_desktop_logging
from .settings import AppSettings, load_settings, resolve_log_root, save_settings

logger = logging.getLogger(__name__)


class DesktopWindow(QtWidgets.QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("地图数据工作台")
        self.resize(1320, 880)

        self._settings = load_settings()
        self.base_url_input = QtWidgets.QLineEdit("http://127.0.0.1:8000")
        self.base_url_input.setPlaceholderText("http://127.0.0.1:8000")
        self.data_root_input = QtWidgets.QLineEdit(self._settings.data_store_root)
        self.data_root_input.setPlaceholderText(str((Path.cwd() / ".data-store").resolve()))
        self.log_root_input = QtWidgets.QLineEdit(self._settings.log_root)
        self.log_root_input.setPlaceholderText(str(resolve_log_root()))
        self.data_root_button = QtWidgets.QPushButton("浏览")
        self.log_root_button = QtWidgets.QPushButton("浏览")
        self.health_button = QtWidgets.QPushButton("检查服务")
        self.start_api_button = QtWidgets.QPushButton("启动本地服务")
        self.stop_api_button = QtWidgets.QPushButton("停止本地服务")
        self.service_status = QtWidgets.QLabel("未检查")
        self.service_status.setObjectName("StatusBadge")
        self.service_status_detail = QtWidgets.QLabel("尚未连接服务。")
        self.service_status_detail.setObjectName("SectionSubtitle")
        self.window_title_label = QtWidgets.QLabel("地图数据工作台")
        self.window_title_label.setObjectName("WindowTitle")
        self.window_subtitle_label = QtWidgets.QLabel("围绕数据管理、切片、发布与转换的一体化本地工作流。")
        self.window_subtitle_label.setObjectName("WindowSubtitle")
        self.tool_title_label = QtWidgets.QLabel()
        self.tool_title_label.setObjectName("SectionTitle")
        self.tool_desc_label = QtWidgets.QLabel()
        self.tool_desc_label.setObjectName("SectionSubtitle")
        self.tool_desc_label.setWordWrap(True)
        self.clear_log_button = QtWidgets.QPushButton("清空日志")
        self.log_output = QtWidgets.QPlainTextEdit()
        self.log_output.setReadOnly(True)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setDocumentMode(True)
        self.tabs.setElideMode(QtCore.Qt.ElideRight)
        self.tabs.addTab(DataManagementTab(self), "数据管理")
        self.tabs.addTab(LogManagementTab(self), "日志管理")
        self.tabs.addTab(TileSliceTab(self), "地图切片")
        self.tabs.addTab(MapMergeTab(self), "地图合并")
        self.tabs.addTab(VectorTab(self, "convert"), "矢量格式转换")
        self.tabs.addTab(VectorTab(self, "transform"), "坐标转换")
        self.tabs.addTab(TileTab(self), "瓦片格式转换")
        self.tabs.addTab(TileCompressionTab(self), "瓦片压缩")
        self.tabs.addTab(ServicePublishTab(self), "地图服务发布")

        self._health_worker: WorkerThread | None = None
        self._server_process: QtCore.QProcess | None = None
        self._server_command: list[str] = []

        self._build_ui()
        self._bind_events()
        self._set_service_status("未检查", state="stopped", detail="尚未连接服务。")
        self._update_tool_context(self.tabs.currentIndex())
        apply_button_roles(self)

    def _build_ui(self) -> None:
        central = QtWidgets.QWidget()
        central.setObjectName("CentralRoot")
        self.setCentralWidget(central)
        root_layout = QtWidgets.QVBoxLayout(central)
        root_layout.setContentsMargins(18, 18, 18, 18)
        root_layout.setSpacing(14)

        workspace_card = QtWidgets.QFrame()
        workspace_card.setProperty("card", True)
        workspace_layout = QtWidgets.QVBoxLayout(workspace_card)
        workspace_layout.setContentsMargins(18, 16, 18, 16)
        workspace_layout.setSpacing(14)

        header_layout = QtWidgets.QHBoxLayout()
        header_layout.setSpacing(16)

        title_layout = QtWidgets.QVBoxLayout()
        title_layout.setSpacing(4)
        title_layout.addWidget(self.window_title_label)
        title_layout.addWidget(self.window_subtitle_label)
        title_layout.addStretch()

        status_layout = QtWidgets.QVBoxLayout()
        status_layout.setSpacing(4)
        status_title = QtWidgets.QLabel("服务状态")
        status_title.setObjectName("SectionTitle")
        status_layout.addWidget(status_title)
        status_layout.addWidget(self.service_status, alignment=QtCore.Qt.AlignLeft)
        status_layout.addWidget(self.service_status_detail)
        status_layout.addStretch()

        header_layout.addLayout(title_layout, stretch=4)
        header_layout.addLayout(status_layout, stretch=2)

        service_layout = QtWidgets.QGridLayout()
        service_layout.setHorizontalSpacing(12)
        service_layout.setVerticalSpacing(10)
        service_layout.setColumnStretch(1, 4)
        service_layout.setColumnStretch(6, 2)
        service_layout.addWidget(QtWidgets.QLabel("服务地址"), 0, 0)
        service_layout.addWidget(self.base_url_input, 0, 1, 1, 3)
        service_layout.addWidget(self.health_button, 0, 4)
        service_layout.addWidget(self.start_api_button, 0, 5)
        service_layout.addWidget(self.stop_api_button, 0, 6)
        service_layout.addWidget(QtWidgets.QLabel("数据仓库"), 1, 0)
        service_layout.addWidget(self.data_root_input, 1, 1, 1, 5)
        service_layout.addWidget(self.data_root_button, 1, 6)
        service_layout.addWidget(QtWidgets.QLabel("日志目录"), 2, 0)
        service_layout.addWidget(self.log_root_input, 2, 1, 1, 5)
        service_layout.addWidget(self.log_root_button, 2, 6)

        workspace_layout.addLayout(header_layout)
        workspace_layout.addLayout(service_layout)

        tool_card = QtWidgets.QFrame()
        tool_card.setProperty("card", True)
        tool_layout = QtWidgets.QVBoxLayout(tool_card)
        tool_layout.setContentsMargins(12, 12, 12, 12)
        tool_layout.setSpacing(8)
        tool_layout.addWidget(self.tabs, stretch=1)

        log_card = QtWidgets.QFrame()
        log_card.setProperty("card", True)
        log_layout = QtWidgets.QVBoxLayout(log_card)
        log_layout.setContentsMargins(14, 12, 14, 14)
        log_layout.setSpacing(10)
        log_header = QtWidgets.QHBoxLayout()
        log_title = QtWidgets.QLabel("运行日志")
        log_title.setObjectName("SectionTitle")
        log_hint = QtWidgets.QLabel("保留最近运行过程中的状态和错误输出。")
        log_hint.setObjectName("SectionSubtitle")
        log_header.addWidget(log_title)
        log_header.addSpacing(12)
        log_header.addWidget(log_hint)
        log_header.addStretch()
        log_header.addWidget(self.clear_log_button)
        log_layout.addLayout(log_header)
        self.log_output.setMaximumBlockCount(400)
        log_layout.addWidget(self.log_output)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        splitter.addWidget(tool_card)
        splitter.addWidget(log_card)
        splitter.setStretchFactor(0, 6)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([760, 140])

        root_layout.addWidget(workspace_card)
        root_layout.addWidget(splitter, stretch=1)

    def _bind_events(self) -> None:
        self.health_button.clicked.connect(self._check_health)
        self.start_api_button.clicked.connect(self._start_local_api)
        self.stop_api_button.clicked.connect(self._stop_local_api)
        self.data_root_button.clicked.connect(self._choose_data_root)
        self.log_root_button.clicked.connect(self._choose_log_root)
        self.clear_log_button.clicked.connect(self._clear_log_output)
        self.data_root_input.editingFinished.connect(self._save_app_settings)
        self.log_root_input.editingFinished.connect(self._save_app_settings)
        self.tabs.currentChanged.connect(self._update_tool_context)

    def append_log(self, message: str, level: int = logging.INFO) -> None:
        timestamp = QtCore.QDateTime.currentDateTime().toString("yyyy-MM-dd HH:mm:ss")
        formatted = f"[{timestamp}] {message}"
        self.log_output.appendPlainText(formatted)
        logger.log(level, message)

    def show_error(self, message: str) -> None:
        self.append_log(f"错误：{message}", level=logging.ERROR)
        QtWidgets.QMessageBox.critical(self, "执行失败", message)

    def _clear_log_output(self) -> None:
        self.log_output.clear()
        self.append_log("已清空当前窗口日志面板。")

    def _set_service_status(self, text: str, *, state: str, detail: str) -> None:
        self.service_status.setText(text)
        self.service_status.setProperty("state", state)
        self.service_status.style().unpolish(self.service_status)
        self.service_status.style().polish(self.service_status)
        self.service_status_detail.setText(detail)

    def _update_tool_context(self, index: int) -> None:
        tab_text = self.tabs.tabText(index) if 0 <= index < self.tabs.count() else "工具区"
        self.tool_title_label.setText(tab_text)
        self.tool_desc_label.setText(TAB_DESCRIPTIONS.get(tab_text, "执行当前工具页对应的数据处理任务。"))

    def _choose_data_root(self) -> None:
        current_text = self.data_root_input.text().strip()
        start_dir = current_text or str(Path.cwd())
        selected_dir = QtWidgets.QFileDialog.getExistingDirectory(self, "选择数据仓库目录", start_dir)
        if not selected_dir:
            return
        self.data_root_input.setText(selected_dir)
        self._save_app_settings()

    def _choose_log_root(self) -> None:
        current_text = self.log_root_input.text().strip()
        start_dir = current_text or str(Path.cwd())
        selected_dir = QtWidgets.QFileDialog.getExistingDirectory(self, "选择日志输出目录", start_dir)
        if not selected_dir:
            return
        self.log_root_input.setText(selected_dir)
        self._save_app_settings()

    def _save_app_settings(self) -> None:
        data_root = self.data_root_input.text().strip()
        log_root = self.log_root_input.text().strip()
        if data_root:
            normalized_root = str(Path(data_root).expanduser().resolve(strict=False))
        else:
            normalized_root = ""
        if log_root:
            normalized_log_root = str(Path(log_root).expanduser().resolve(strict=False))
        else:
            normalized_log_root = ""

        self._settings = AppSettings(data_store_root=normalized_root, log_root=normalized_log_root)
        save_settings(self._settings)
        configure_desktop_logging(normalized_log_root or None)
        if normalized_root != self.data_root_input.text().strip():
            self.data_root_input.setText(normalized_root)
        if normalized_log_root != self.log_root_input.text().strip():
            self.log_root_input.setText(normalized_log_root)

    def _check_health(self) -> None:
        try:
            base_url = normalize_base_url(self.base_url_input.text())
        except ValueError as exc:
            self.show_error(str(exc))
            return

        self.health_button.setEnabled(False)
        self._set_service_status("检查中...", state="starting", detail=f"正在检查 {base_url}")
        self._health_worker = WorkerThread(lambda: check_health(base_url), self)
        self._health_worker.succeeded.connect(self._handle_health_success)
        self._health_worker.failed.connect(self._handle_health_error)
        self._health_worker.finished.connect(self._handle_health_finished)
        self._health_worker.start()

    def _handle_health_success(self, payload: object) -> None:
        assert isinstance(payload, dict)
        raw_status = str(payload.get("status", "未知"))
        display_status = "正常" if raw_status == "ok" else raw_status
        self._set_service_status(f"在线：{display_status}", state="online", detail="服务连接正常，可直接使用各工具页。")
        self.append_log(f"服务健康检查成功：{display_status}")
        data_store_root = payload.get("data_store_root")
        if data_store_root:
            self.append_log(f"当前服务数据仓库：{data_store_root}")
        published_services_root = payload.get("published_services_root")
        if published_services_root:
            self.append_log(f"当前地图服务目录：{published_services_root}")
        log_root = payload.get("log_root")
        if log_root:
            self.append_log(f"当前服务日志目录：{log_root}")

    def _handle_health_error(self, message: str) -> None:
        self._set_service_status("不可用", state="offline", detail="未能连接到当前服务地址，请检查服务是否启动。")
        self.show_error(message)

    def _handle_health_finished(self) -> None:
        self.health_button.setEnabled(True)
        self._health_worker = None

    def _start_local_api(self) -> None:
        if self._server_process and self._server_process.state() != QtCore.QProcess.NotRunning:
            self.append_log("本地服务已在运行。")
            return

        try:
            normalized_url = normalize_base_url(self.base_url_input.text())
        except ValueError as exc:
            self.show_error(str(exc))
            return

        try:
            existing = check_health(normalized_url, timeout=1.0)
        except Exception:
            existing = None
        if isinstance(existing, dict) and str(existing.get("status", "")).lower() == "ok":
            self._set_service_status("在线：正常", state="online", detail="检测到服务已在运行，当前窗口将直接复用它。")
            self.append_log(f"检测到服务已在运行，直接使用：{normalized_url}")
            data_store_root = existing.get("data_store_root")
            if data_store_root:
                self.append_log(f"当前服务数据仓库：{data_store_root}")
            self.base_url_input.setText(normalized_url)
            return

        parts = urlsplit(normalized_url)
        host = parts.hostname or "127.0.0.1"
        port = parts.port or 8000
        data_root = self.data_root_input.text().strip()
        log_root = self.log_root_input.text().strip()
        self._save_app_settings()
        python_executable = resolve_python_executable()

        self._server_process = QtCore.QProcess(self)
        self._server_process.setProcessChannelMode(QtCore.QProcess.MergedChannels)
        self._server_process.readyReadStandardOutput.connect(self._consume_server_output)
        self._server_process.started.connect(
            lambda: self.append_log(f"本地 FastAPI 服务启动命令：{' '.join(self._server_command)}")
        )
        self._server_process.finished.connect(self._handle_server_finished)
        self._server_process.errorOccurred.connect(self._handle_server_process_error)

        start_args = ["-m", "map_data_converter", "--host", host, "--port", str(port)]
        if data_root:
            start_args.extend(["--data-root", data_root])
        if log_root:
            start_args.extend(["--log-root", log_root])
        self._server_command = [python_executable, *start_args]

        self._server_process.start(
            python_executable,
            start_args,
        )
        if not self._server_process.waitForStarted(5000):
            self.show_error("无法启动本地 FastAPI 服务。")
            self._server_process = None
            return

        self.base_url_input.setText(normalized_url)
        self._set_service_status("启动中", state="starting", detail=f"正在启动本地服务：{host}:{port}")

    def _stop_local_api(self, silent: bool = False) -> None:
        if not self._server_process or self._server_process.state() == QtCore.QProcess.NotRunning:
            if not silent:
                self.append_log("本地服务未运行。")
            return
        self._server_process.terminate()
        if not self._server_process.waitForFinished(5000):
            self._server_process.kill()
        self._set_service_status("已停止", state="stopped", detail="本地服务已停止，可重新启动或连接其他地址。")
        if not silent:
            self.append_log("本地 FastAPI 服务已停止。")

    def _consume_server_output(self) -> None:  # pragma: no cover - Qt process orchestration
        if not self._server_process:
            return
        output = bytes(self._server_process.readAllStandardOutput()).decode("utf-8", errors="replace").strip()
        if output:
            self.append_log(output)

    def _handle_server_finished(
        self,
        exit_code: int,
        exit_status: QtCore.QProcess.ExitStatus,
    ) -> None:  # pragma: no cover - Qt process orchestration
        self._consume_server_output()
        status_name = "正常退出" if exit_status == QtCore.QProcess.NormalExit else "异常退出"
        self._set_service_status("未运行", state="stopped", detail=f"本地服务进程已退出：{status_name}。")
        self.append_log(f"本地 FastAPI 服务进程已退出。exit_code={exit_code}, status={status_name}")
        self._server_process = None
        self._server_command = []

    def _handle_server_process_error(
        self,
        error: QtCore.QProcess.ProcessError,
    ) -> None:  # pragma: no cover - Qt process orchestration
        self._consume_server_output()
        self._set_service_status("异常退出", state="offline", detail="本地服务进程发生错误，请查看下方运行日志。")
        self.append_log(f"本地 FastAPI 服务进程错误：{int(error)}")

    def closeEvent(self, event: QtCore.QEvent) -> None:  # pragma: no cover - Qt lifecycle
        self._save_app_settings()
        self._stop_local_api(silent=True)
        super().closeEvent(event)

def main() -> int:
    configure_qt_runtime()
    configure_desktop_logging()
    application = QtWidgets.QApplication(sys.argv)
    application.setStyle("Fusion")
    application.setStyleSheet(DESKTOP_STYLESHEET)
    window = DesktopWindow()
    window.show()
    return application.exec_()
