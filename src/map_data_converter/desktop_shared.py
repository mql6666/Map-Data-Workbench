# -*- coding: utf-8 -*-
from __future__ import annotations

import io
import os
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image
from PyQt5 import QtCore, QtGui, QtNetwork, QtWidgets

VECTOR_OUTPUT_FORMATS = ["geojson", "json", "kml", "shp"]
TILE_FORMATS = ["png", "jpg", "jpeg", "webp"]
DATA_FORMATS = ["geojson", "json", "kml", "shp", "tif", "tiff", "img"]
LOSSY_TILE_FORMATS = ["webp", "jpg", "jpeg"]
RASTER_FILE_FILTER = "栅格文件 (*.tif *.tiff *.img *.png *.jpg *.jpeg *.webp *.bmp);;所有文件 (*.*)"
GEOSPATIAL_RASTER_FILE_FILTER = "地理栅格文件 (*.tif *.tiff *.img);;所有文件 (*.*)"
TILE_COMPRESSION_MODES = [
    ("单文件归档", "archive"),
    ("无损压缩", "lossless"),
    ("有损压缩", "lossy"),
]
TILE_SCHEMES = [
    ("Google XYZ", "xyz"),
    ("TMS", "tms"),
]
RASTER_MERGE_MODES = [
    ("横向拼接", "horizontal"),
    ("纵向拼接", "vertical"),
    ("网格拼接", "grid"),
    ("自动排布", "auto"),
]
RASTER_OUTPUT_FORMATS = ["png", "jpg", "tiff", "webp"]
_DLL_DIRECTORY_HANDLES: list[object] = []

DESKTOP_STYLESHEET = """
QMainWindow {
    background: #eef3fb;
}
QWidget#CentralRoot {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #f4f8ff, stop:1 #edf2f8);
}
QFrame[card="true"] {
    background: rgba(255, 255, 255, 0.96);
    border: 1px solid #d8e2f0;
    border-radius: 18px;
}
QLabel#WindowTitle {
    color: #183153;
    font-size: 24px;
    font-weight: 700;
}
QLabel#WindowSubtitle {
    color: #5f718c;
    font-size: 13px;
}
QLabel#SectionTitle {
    color: #183153;
    font-size: 16px;
    font-weight: 700;
}
QLabel#SectionSubtitle {
    color: #6b7e99;
    font-size: 12px;
}
QLabel#HintText {
    color: #52657f;
    font-size: 12px;
    line-height: 1.4;
}
QLabel#StatusBadge {
    padding: 6px 12px;
    border-radius: 999px;
    font-weight: 600;
    color: #506178;
    background: #edf2f7;
    border: 1px solid #d8e2f0;
}
QLabel#StatusBadge[state="online"] {
    color: #1f7a45;
    background: #e8f7ee;
    border: 1px solid #b7e2c5;
}
QLabel#StatusBadge[state="starting"] {
    color: #986100;
    background: #fff4d6;
    border: 1px solid #f4dea0;
}
QLabel#StatusBadge[state="offline"] {
    color: #8a3043;
    background: #fdecef;
    border: 1px solid #f1c3cc;
}
QLabel#StatusBadge[state="stopped"] {
    color: #5f718c;
    background: #edf2f7;
    border: 1px solid #d8e2f0;
}
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QListWidget, QTableWidget {
    background: #fbfdff;
    color: #1e2d3d;
    border: 1px solid #d3dcea;
    border-radius: 10px;
    padding: 8px 10px;
    selection-background-color: #dfeeff;
    selection-color: #183153;
}
QLineEdit, QComboBox, QSpinBox {
    min-height: 38px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QPlainTextEdit:focus, QListWidget:focus, QTableWidget:focus {
    border: 1px solid #4b86d8;
}
QPushButton {
    min-height: 40px;
    padding: 7px 14px;
    border-radius: 10px;
    border: 1px solid #d1dbeb;
    background: #f4f7fb;
    color: #183153;
    font-weight: 600;
}
QPushButton:hover {
    background: #eef4fc;
}
QPushButton:disabled {
    color: #96a3b8;
    background: #f5f7fb;
    border-color: #e0e7f2;
}
QPushButton[role="primary"] {
    background: #155eef;
    color: white;
    border: 1px solid #155eef;
}
QPushButton[role="primary"]:hover {
    background: #0f4fd1;
}
QPushButton[role="success"] {
    background: #1f7a45;
    color: white;
    border: 1px solid #1f7a45;
}
QPushButton[role="success"]:hover {
    background: #176037;
}
QPushButton[role="danger"] {
    background: #c0364b;
    color: white;
    border: 1px solid #c0364b;
}
QPushButton[role="danger"]:hover {
    background: #a22d40;
}
QPushButton[role="ghost"] {
    background: transparent;
}
QTabWidget::pane {
    border: 1px solid #d8e2f0;
    border-radius: 18px;
    background: rgba(255, 255, 255, 0.96);
    top: -1px;
}
QTabBar::tab {
    min-width: 116px;
    min-height: 40px;
    padding: 10px 14px;
    margin-right: 6px;
    border: 1px solid transparent;
    border-top-left-radius: 12px;
    border-top-right-radius: 12px;
    background: #edf2f8;
    color: #52657f;
    font-weight: 600;
}
QTabBar::tab:selected {
    background: white;
    color: #155eef;
    border: 1px solid #d8e2f0;
    border-bottom-color: white;
}
QHeaderView::section {
    background: #f5f8fd;
    color: #53657e;
    border: none;
    border-bottom: 1px solid #dde6f3;
    padding: 8px;
    font-weight: 700;
}
QScrollArea {
    border: none;
    background: transparent;
}
QSplitter::handle {
    background: transparent;
}
"""

TAB_DESCRIPTIONS = {
    "数据管理": "统一导入、查询、预览和导出本地矢量/栅格数据。",
    "日志管理": "查看服务端和桌面端运行日志，支持下载和清理。",
    "地图切片": "将地理栅格切成 SQLite 瓦片库或本地 z/x/y 瓦片目录。",
    "地图合并": "支持栅格图像合并和多来源瓦片数据集整合。",
    "矢量格式转换": "在 GeoJSON、KML、SHP 等矢量格式之间做转换。",
    "坐标转换": "完成矢量数据的坐标系转换和投影重算。",
    "瓦片格式转换": "在 PNG、JPG、WEBP 等瓦片格式之间做批量转换。",
    "瓦片压缩": "提供归档、无损、有损三种瓦片压缩模式。",
    "地图服务发布": "将 zip 或 sqlite 瓦片源发布成轻量级 XYZ 服务并预览。",
}


@dataclass(slots=True)
class RequestContext:
    save_path: str
    success_message: str
    extract_zip_to_dir: bool = False


@dataclass(slots=True)
class PreviewContext:
    asset_type: str
    asset_id: str
    asset_name: str


def assign_button_role(button: QtWidgets.QPushButton, role: str) -> None:
    button.setProperty("role", role)
    button.setCursor(QtCore.Qt.PointingHandCursor)


def apply_button_roles(root: QtWidgets.QWidget) -> None:
    success_texts = {"启动本地服务"}
    danger_texts = {"停止本地服务", "删除服务", "删除所选", "删除日志"}
    primary_texts = {"开始转换", "开始压缩", "开始切片", "开始合并", "发布服务", "导入数据", "批量导出"}
    ghost_texts = {
        "浏览",
        "关闭",
        "检查服务",
        "查询",
        "刷新",
        "刷新列表",
        "刷新日志",
        "查看详情",
        "查看元数据",
        "查看数据",
        "查看内容",
        "导出数据",
        "下载日志",
        "复制服务地址",
        "预览服务",
        "添加文件",
        "清空列表",
        "清空日志",
    }

    for button in root.findChildren(QtWidgets.QPushButton):
        text = button.text().strip()
        if text in success_texts:
            assign_button_role(button, "success")
        elif text in danger_texts:
            assign_button_role(button, "danger")
        elif text in primary_texts:
            assign_button_role(button, "primary")
        elif text in ghost_texts:
            assign_button_role(button, "ghost")
        else:
            button.setCursor(QtCore.Qt.PointingHandCursor)


def build_card_section(title: str, subtitle: str | None = None) -> tuple[QtWidgets.QFrame, QtWidgets.QVBoxLayout]:
    frame = QtWidgets.QFrame()
    frame.setProperty("card", True)
    layout = QtWidgets.QVBoxLayout(frame)
    layout.setContentsMargins(18, 16, 18, 16)
    layout.setSpacing(12)

    title_label = QtWidgets.QLabel(title)
    title_label.setObjectName("SectionTitle")
    layout.addWidget(title_label)

    if subtitle:
        subtitle_label = QtWidgets.QLabel(subtitle)
        subtitle_label.setObjectName("SectionSubtitle")
        subtitle_label.setWordWrap(True)
        layout.addWidget(subtitle_label)

    return frame, layout


def build_form_layout() -> QtWidgets.QFormLayout:
    form = QtWidgets.QFormLayout()
    form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
    form.setFormAlignment(QtCore.Qt.AlignTop)
    form.setLabelAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
    form.setHorizontalSpacing(16)
    form.setVerticalSpacing(12)
    return form


def wrap_scroll_content(widget: QtWidgets.QWidget, *, margins: tuple[int, int, int, int] = (4, 4, 4, 4)) -> QtWidgets.QVBoxLayout:
    outer_layout = QtWidgets.QVBoxLayout(widget)
    outer_layout.setContentsMargins(0, 0, 0, 0)
    outer_layout.setSpacing(0)

    scroll = QtWidgets.QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtWidgets.QFrame.NoFrame)

    content = QtWidgets.QWidget()
    scroll.setWidget(content)
    outer_layout.addWidget(scroll)

    content_layout = QtWidgets.QVBoxLayout(content)
    content_layout.setContentsMargins(*margins)
    content_layout.setSpacing(16)
    return content_layout


def build_hint_list(items: list[str]) -> QtWidgets.QWidget:
    container = QtWidgets.QWidget()
    layout = QtWidgets.QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(10)
    for item in items:
        label = QtWidgets.QLabel(f"• {item}")
        label.setObjectName("HintText")
        label.setWordWrap(True)
        layout.addWidget(label)
    layout.addStretch()
    return container


def build_action_strip(
    button: QtWidgets.QPushButton,
    status_label: QtWidgets.QLabel,
    *,
    button_text: str | None = None,
) -> QtWidgets.QFrame:
    frame, layout = build_card_section("执行操作", "确认参数后执行，当前状态会在这里即时反馈。")
    if button_text:
        button.setText(button_text)
    button.setMinimumHeight(54)
    status_label.setObjectName("HintText")
    layout.addWidget(status_label)
    layout.addWidget(button)
    return frame


def configure_qt_runtime() -> None:
    pyqt_root = Path(QtCore.__file__).resolve().parent
    qt_root = pyqt_root / "Qt5"
    plugin_root = qt_root / "plugins"
    platform_root = plugin_root / "platforms"
    bin_root = qt_root / "bin"

    if bin_root.exists():
        current_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{bin_root}{os.pathsep}{current_path}" if current_path else str(bin_root)
        if hasattr(os, "add_dll_directory"):
            try:
                _DLL_DIRECTORY_HANDLES.append(os.add_dll_directory(str(bin_root)))
            except OSError:
                pass
    os.environ.pop("QT_PLUGIN_PATH", None)
    os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
    if plugin_root.exists():
        QtCore.QCoreApplication.setLibraryPaths([str(plugin_root)])
    if platform_root.exists():
        QtCore.QCoreApplication.addLibraryPath(str(platform_root.parent))


def format_size(size_bytes: int) -> str:
    value = float(size_bytes)
    units = ["B", "KB", "MB", "GB"]
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{size_bytes} B"


def resolve_python_executable() -> str:
    candidates = [
        Path(sys.executable),
        Path(getattr(sys, "_base_executable", "")) if getattr(sys, "_base_executable", "") else None,
        Path(sys.executable).with_name("python.exe"),
        Path(sys.executable).with_name("pythonw.exe"),
    ]
    seen: set[str] = set()
    for candidate in candidates:
        if candidate is None:
            continue
        normalized = str(candidate)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        if candidate.exists() and candidate.name.lower().startswith("python"):
            return normalized
    return sys.executable


class WorkerThread(QtCore.QThread):
    succeeded = QtCore.pyqtSignal(object)
    failed = QtCore.pyqtSignal(str)

    def __init__(self, task: Callable[[], object], parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._task = task

    def run(self) -> None:  # pragma: no cover - Qt thread orchestration
        try:
            result = self._task()
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(result)


class RasterPreviewDialog(QtWidgets.QDialog):
    def __init__(
        self,
        *,
        title: str,
        pixmap: QtGui.QPixmap,
        metadata_text: str,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(960, 720)

        image_label = QtWidgets.QLabel()
        image_label.setAlignment(QtCore.Qt.AlignCenter)
        image_label.setPixmap(pixmap)

        scroll_area = QtWidgets.QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setAlignment(QtCore.Qt.AlignCenter)
        scroll_area.setWidget(image_label)

        metadata_output = QtWidgets.QPlainTextEdit()
        metadata_output.setReadOnly(True)
        metadata_output.setPlainText(metadata_text)
        metadata_output.setMaximumHeight(180)

        close_button = QtWidgets.QPushButton("关闭")
        close_button.clicked.connect(self.accept)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(scroll_area, stretch=4)
        layout.addWidget(QtWidgets.QLabel("预览信息"))
        layout.addWidget(metadata_output, stretch=1)
        layout.addWidget(close_button, alignment=QtCore.Qt.AlignRight)


class TileMapPreviewWidget(QtWidgets.QWidget):
    statusChanged = QtCore.pyqtSignal(str)
    zoomChanged = QtCore.pyqtSignal(int)

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(320)
        self.setMouseTracking(True)
        self.setCursor(QtCore.Qt.OpenHandCursor)

        self._network = QtNetwork.QNetworkAccessManager(self)
        self._network.finished.connect(self._handle_reply_finished)
        self._reply_to_key: dict[QtNetwork.QNetworkReply, tuple[int, int, int]] = {}
        self._tile_cache: dict[tuple[int, int, int], QtGui.QPixmap] = {}
        self._missing_tiles: set[tuple[int, int, int]] = set()
        self._service: dict[str, object] | None = None
        self._service_id: str | None = None
        self._url_template: str | None = None
        self._zoom_bounds: dict[int, dict[str, int]] = {}
        self._min_zoom = 0
        self._max_zoom = 0
        self._zoom = 0
        self._tile_size = 256
        self._center_world = QtCore.QPointF(128.0, 128.0)
        self._reset_zoom = 0
        self._reset_center = QtCore.QPointF(128.0, 128.0)
        self._dragging = False
        self._last_drag_pos = QtCore.QPoint()

    def clear_service(self) -> None:
        self._abort_requests()
        self._tile_cache.clear()
        self._missing_tiles.clear()
        self._reply_to_key.clear()
        self._service = None
        self._service_id = None
        self._url_template = None
        self._zoom_bounds = {}
        self._zoom = 0
        self._min_zoom = 0
        self._max_zoom = 0
        self._center_world = QtCore.QPointF(128.0, 128.0)
        self._reset_zoom = 0
        self._reset_center = QtCore.QPointF(128.0, 128.0)
        self.zoomChanged.emit(self._zoom)
        self.statusChanged.emit("当前没有可预览的地图服务。")
        self.update()

    def set_service(self, service: dict[str, object] | None, *, reset_view: bool = False) -> None:
        if service is None:
            self.clear_service()
            return

        next_service_id = str(service.get("service_id", "") or "")
        url_template = str(service.get("url_template", "") or "")
        if not next_service_id or not url_template:
            self.clear_service()
            return

        service_changed = next_service_id != self._service_id
        self._service = dict(service)
        self._service_id = next_service_id
        self._url_template = url_template
        self._min_zoom = int(service.get("min_zoom", 0) or 0)
        self._max_zoom = int(service.get("max_zoom", self._min_zoom) or self._min_zoom)
        self._min_zoom = max(0, self._min_zoom)
        self._max_zoom = max(self._min_zoom, self._max_zoom)
        self._zoom_bounds = self._parse_zoom_bounds(service.get("zoom_bounds"))

        preview_tile = service.get("preview_tile")
        if isinstance(preview_tile, dict):
            zoom = int(preview_tile.get("z", self._min_zoom) or self._min_zoom)
            tile_x = int(preview_tile.get("x", 0) or 0)
            tile_y = int(preview_tile.get("y", 0) or 0)
        else:
            zoom = self._min_zoom
            tile_x = 0
            tile_y = 0

        zoom = max(self._min_zoom, min(self._max_zoom, zoom))
        reset_center = QtCore.QPointF((tile_x + 0.5) * self._tile_size, (tile_y + 0.5) * self._tile_size)

        if service_changed:
            self._abort_requests()
            self._tile_cache.clear()
            self._missing_tiles.clear()
            self._reply_to_key.clear()

        if service_changed or reset_view:
            self._zoom = zoom
            self._center_world = QtCore.QPointF(reset_center)
            self._reset_zoom = zoom
            self._reset_center = QtCore.QPointF(reset_center)
            self._normalize_center()
            self.zoomChanged.emit(self._zoom)

        self.statusChanged.emit(
            f"已加载服务 {service.get('name', next_service_id)}，当前层级 {self._zoom}。可使用滚轮缩放，拖拽平移。"
        )
        self.update()

    def reset_view(self) -> None:
        if self._service_id is None:
            return
        self._zoom = self._reset_zoom
        self._center_world = QtCore.QPointF(self._reset_center)
        self._normalize_center()
        self.zoomChanged.emit(self._zoom)
        self.statusChanged.emit(f"已重置到默认视图，当前层级 {self._zoom}。")
        self.update()

    def zoom_in(self) -> None:
        self._set_zoom(self._zoom + 1)

    def zoom_out(self) -> None:
        self._set_zoom(self._zoom - 1)

    def current_zoom(self) -> int:
        return self._zoom

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # pragma: no cover - Qt rendering
        del event
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing, False)
        painter.fillRect(self.rect(), QtGui.QColor("#f7faff"))

        inner_rect = self.rect().adjusted(1, 1, -1, -1)
        painter.setPen(QtGui.QPen(QtGui.QColor("#d7e3f1"), 1))
        painter.drawRoundedRect(inner_rect, 14, 14)

        if not self._service_id or not self._url_template:
            self._draw_empty_state(painter, "请选择一条服务后查看地图预览。")
            return

        tile_count = 2 ** self._zoom
        if tile_count <= 0:
            self._draw_empty_state(painter, "当前服务没有可用的瓦片层级。")
            return

        zoom_bounds = self._zoom_bounds.get(self._zoom)
        if zoom_bounds is not None:
            min_tile_x = int(zoom_bounds["min_x"])
            max_tile_x = int(zoom_bounds["max_x"])
            min_tile_y = int(zoom_bounds["min_y"])
            max_tile_y = int(zoom_bounds["max_y"])
        else:
            min_tile_x = 0
            max_tile_x = tile_count - 1
            min_tile_y = 0
            max_tile_y = tile_count - 1

        top_left_x = self._center_world.x() - (self.width() / 2)
        top_left_y = self._center_world.y() - (self.height() / 2)
        start_tile_x = max(min_tile_x, int(top_left_x // self._tile_size) - 1)
        end_tile_x = min(max_tile_x, int((top_left_x + self.width()) // self._tile_size) + 1)
        start_tile_y = max(min_tile_y, int(top_left_y // self._tile_size) - 1)
        end_tile_y = min(max_tile_y, int((top_left_y + self.height()) // self._tile_size) + 1)

        painter.setClipRect(inner_rect)

        for tile_x in range(start_tile_x, end_tile_x + 1):
            for tile_y in range(start_tile_y, end_tile_y + 1):
                draw_x = int((tile_x * self._tile_size) - top_left_x)
                draw_y = int((tile_y * self._tile_size) - top_left_y)
                rect = QtCore.QRect(draw_x, draw_y, self._tile_size, self._tile_size)
                tile_key = (self._zoom, tile_x, tile_y)
                pixmap = self._tile_cache.get(tile_key)

                if pixmap is not None and not pixmap.isNull():
                    painter.drawPixmap(rect, pixmap)
                else:
                    self._draw_placeholder_tile(painter, rect)
                    if tile_key not in self._missing_tiles:
                        self._request_tile(tile_key)

        painter.setClipping(False)
        overlay_rect = QtCore.QRect(14, 14, 172, 34)
        painter.setPen(QtCore.Qt.NoPen)
        painter.setBrush(QtGui.QColor(18, 35, 58, 210))
        painter.drawRoundedRect(overlay_rect, 12, 12)
        painter.setPen(QtGui.QColor("white"))
        painter.drawText(overlay_rect.adjusted(12, 0, -12, 0), QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft, f"缩放层级 Z{self._zoom}")

    def wheelEvent(self, event: QtGui.QWheelEvent) -> None:  # pragma: no cover - Qt interaction
        if event.angleDelta().y() > 0:
            self._set_zoom(self._zoom + 1, anchor=event.position())
        elif event.angleDelta().y() < 0:
            self._set_zoom(self._zoom - 1, anchor=event.position())
        event.accept()

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # pragma: no cover - Qt interaction
        if event.button() == QtCore.Qt.LeftButton and self._service_id:
            self._dragging = True
            self._last_drag_pos = event.pos()
            self.setCursor(QtCore.Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:  # pragma: no cover - Qt interaction
        if self._dragging and self._service_id:
            delta = event.pos() - self._last_drag_pos
            self._last_drag_pos = event.pos()
            self._center_world -= QtCore.QPointF(float(delta.x()), float(delta.y()))
            self._normalize_center()
            self.statusChanged.emit(f"正在浏览地图，当前层级 {self._zoom}。")
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # pragma: no cover - Qt interaction
        if event.button() == QtCore.Qt.LeftButton and self._dragging:
            self._dragging = False
            self.setCursor(QtCore.Qt.OpenHandCursor if self._service_id else QtCore.Qt.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event: QtCore.QEvent) -> None:  # pragma: no cover - Qt interaction
        if not self._dragging:
            self.setCursor(QtCore.Qt.OpenHandCursor if self._service_id else QtCore.Qt.ArrowCursor)
        super().leaveEvent(event)

    def _set_zoom(self, zoom: int, *, anchor: QtCore.QPointF | None = None) -> None:
        if self._service_id is None:
            return
        target_zoom = max(self._min_zoom, min(self._max_zoom, zoom))
        if target_zoom == self._zoom:
            return

        if anchor is None:
            anchor = QtCore.QPointF(self.width() / 2, self.height() / 2)

        world_before = self._screen_to_world(anchor)
        scale = 2 ** (target_zoom - self._zoom)
        self._zoom = target_zoom
        world_after = QtCore.QPointF(world_before.x() * scale, world_before.y() * scale)
        self._center_world = QtCore.QPointF(
            world_after.x() - anchor.x() + (self.width() / 2),
            world_after.y() - anchor.y() + (self.height() / 2),
        )
        self._normalize_center()
        self.zoomChanged.emit(self._zoom)
        self.statusChanged.emit(f"已切换到缩放层级 {self._zoom}。")
        self.update()

    def _screen_to_world(self, screen_point: QtCore.QPointF) -> QtCore.QPointF:
        top_left_x = self._center_world.x() - (self.width() / 2)
        top_left_y = self._center_world.y() - (self.height() / 2)
        return QtCore.QPointF(top_left_x + screen_point.x(), top_left_y + screen_point.y())

    def _normalize_center(self) -> None:
        tile_count = max(1, 2 ** self._zoom)
        world_size = self._tile_size * tile_count
        x_value = self._center_world.x()
        y_value = self._center_world.y()

        zoom_bounds = self._zoom_bounds.get(self._zoom)
        if zoom_bounds is not None:
            min_center_x = (int(zoom_bounds["min_x"]) * self._tile_size) + (self._tile_size / 2)
            max_center_x = (int(zoom_bounds["max_x"]) * self._tile_size) + (self._tile_size / 2)
            min_center_y = (int(zoom_bounds["min_y"]) * self._tile_size) + (self._tile_size / 2)
            max_center_y = (int(zoom_bounds["max_y"]) * self._tile_size) + (self._tile_size / 2)
            x_value = min(max(x_value, min_center_x), max_center_x)
            y_value = min(max(y_value, min_center_y), max_center_y)
        else:
            if world_size > 0:
                x_value %= world_size

            min_y = 0.0
            max_y = float(world_size)
            if y_value < min_y:
                y_value = min_y
            elif y_value > max_y:
                y_value = max_y

        self._center_world = QtCore.QPointF(x_value, y_value)

    def _request_tile(self, tile_key: tuple[int, int, int]) -> None:
        if tile_key in self._tile_cache:
            return
        if tile_key in self._reply_to_key.values():
            return
        if not self._url_template:
            return

        url = (
            self._url_template.replace("{z}", str(tile_key[0]))
            .replace("{x}", str(tile_key[1]))
            .replace("{y}", str(tile_key[2]))
        )
        reply = self._network.get(QtNetwork.QNetworkRequest(QtCore.QUrl(url)))
        self._reply_to_key[reply] = tile_key

    def _handle_reply_finished(self, reply: QtNetwork.QNetworkReply) -> None:  # pragma: no cover - Qt network
        tile_key = self._reply_to_key.pop(reply, None)
        if tile_key is None:
            reply.deleteLater()
            return

        try:
            if reply.error() == QtNetwork.QNetworkReply.NoError:
                payload = bytes(reply.readAll())
                pixmap = QtGui.QPixmap()
                if pixmap.loadFromData(payload):
                    self._tile_cache[tile_key] = pixmap
                    self.update()
                else:
                    self._missing_tiles.add(tile_key)
            else:
                self._missing_tiles.add(tile_key)
        finally:
            reply.deleteLater()

    def _abort_requests(self) -> None:
        for reply in list(self._reply_to_key):
            reply.abort()
            reply.deleteLater()
        self._reply_to_key.clear()

    def _draw_empty_state(self, painter: QtGui.QPainter, text: str) -> None:
        painter.setPen(QtGui.QColor("#6b7e99"))
        painter.drawText(self.rect().adjusted(24, 24, -24, -24), QtCore.Qt.AlignCenter | QtCore.Qt.TextWordWrap, text)

    def _draw_placeholder_tile(self, painter: QtGui.QPainter, rect: QtCore.QRect) -> None:
        painter.fillRect(rect, QtGui.QColor("#f4f8fd"))
        painter.setPen(QtGui.QPen(QtGui.QColor("#dbe5f2"), 1))
        painter.drawRect(rect)

    def _parse_zoom_bounds(self, raw_value: object) -> dict[int, dict[str, int]]:
        if not isinstance(raw_value, dict):
            return {}
        bounds: dict[int, dict[str, int]] = {}
        for raw_zoom, payload in raw_value.items():
            if not isinstance(payload, dict):
                continue
            try:
                zoom_value = int(raw_zoom)
                bounds[zoom_value] = {
                    "min_x": int(payload["min_x"]),
                    "max_x": int(payload["max_x"]),
                    "min_y": int(payload["min_y"]),
                    "max_y": int(payload["max_y"]),
                    "count": int(payload.get("count", 0)),
                }
            except (KeyError, TypeError, ValueError):
                continue
        return bounds


def build_raster_preview_pixmap(content: bytes) -> QtGui.QPixmap:
    with Image.open(io.BytesIO(content)) as image:
        preview_image = image.copy()
        preview_image.thumbnail((1400, 900), Image.Resampling.LANCZOS)
        if preview_image.mode not in {"RGB", "RGBA"}:
            preview_image = preview_image.convert("RGBA")

        buffer = io.BytesIO()
        preview_image.save(buffer, format="PNG")

    pixmap = QtGui.QPixmap()
    if not pixmap.loadFromData(buffer.getvalue(), "PNG"):
        raise RuntimeError("无法在客户端内部渲染该栅格预览。")
    return pixmap


def extract_download_archive(payload: object, target_dir: str | Path) -> Path:
    from .desktop_api import DownloadPayload

    if not isinstance(payload, DownloadPayload):
        raise RuntimeError("下载结果格式不正确。")

    destination = Path(target_dir)
    if destination.exists() and destination.is_file():
        raise ValueError(f"输出路径已存在且不是目录：{destination}")
    destination.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(io.BytesIO(payload.content)) as archive:
            archive.extractall(destination)
    except zipfile.BadZipFile as exc:  # pragma: no cover - depends on remote response
        raise RuntimeError("服务端返回的切片结果不是有效的 ZIP 压缩包。") from exc
    return destination


class FileField(QtWidgets.QWidget):
    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.line_edit = QtWidgets.QLineEdit()
        self.button = QtWidgets.QPushButton("浏览")

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.line_edit)
        layout.addWidget(self.button)

    def text(self) -> str:
        return self.line_edit.text().strip()

    def setText(self, value: str) -> None:
        self.line_edit.setText(value)
