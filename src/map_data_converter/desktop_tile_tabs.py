# -*- coding: utf-8 -*-
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from PyQt5 import QtCore, QtGui, QtWidgets

from .desktop_api import (
    DownloadPayload,
    delete_json,
    download_from_url,
    normalize_base_url,
    prepare_bundle_upload,
    request_json,
    save_download,
    suggested_tile_filename,
    upload_and_download,
    upload_file_and_get_json,
)
from .desktop_shared import (
    GEOSPATIAL_RASTER_FILE_FILTER,
    LOSSY_TILE_FORMATS,
    RASTER_FILE_FILTER,
    RASTER_MERGE_MODES,
    RASTER_OUTPUT_FORMATS,
    RequestContext,
    TILE_COMPRESSION_MODES,
    TILE_FORMATS,
    TILE_SCHEMES,
    FileField,
    RasterPreviewDialog,
    TileMapPreviewWidget,
    WorkerThread,
    build_action_strip as _build_action_strip,
    build_card_section as _build_card_section,
    build_form_layout as _build_form_layout,
    build_hint_list as _build_hint_list,
    build_raster_preview_pixmap,
    extract_download_archive,
    wrap_scroll_content as _wrap_scroll_content,
)

if TYPE_CHECKING:
    from .desktop_window import DesktopWindow


class TileTab(QtWidgets.QWidget):
    def __init__(self, window: "DesktopWindow", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.window = window
        self._worker: WorkerThread | None = None

        self.input_field = FileField()
        self.output_field = FileField()
        self.target_format = QtWidgets.QComboBox()
        self.target_format.addItems(TILE_FORMATS)
        self.source_format = QtWidgets.QComboBox()
        self.source_format.addItem("Auto detect", "")
        for item in TILE_FORMATS:
            self.source_format.addItem(item, item)
        self.quality = QtWidgets.QSpinBox()
        self.quality.setRange(1, 100)
        self.quality.setValue(90)
        self.run_button = QtWidgets.QPushButton("开始转换")
        self.status_label = QtWidgets.QLabel("等待执行")
        self.input_field.line_edit.setPlaceholderText("选择待转换的瓦片压缩包，例如 tiles.zip")
        self.output_field.line_edit.setPlaceholderText("选择转换结果保存路径")

        self._build_ui()
        self._bind_events()

    def _build_ui(self) -> None:
        root_layout = _wrap_scroll_content(self)

        split_layout = QtWidgets.QHBoxLayout()
        split_layout.setSpacing(16)

        left_column = QtWidgets.QVBoxLayout()
        left_column.setSpacing(16)

        io_card, io_layout = _build_card_section("输入与输出", "先选择原始瓦片包，再确定输出格式和结果文件位置。")
        io_form = _build_form_layout()
        io_form.addRow("输入压缩包", self.input_field)
        io_form.addRow("输出压缩包", self.output_field)
        io_layout.addLayout(io_form)
        left_column.addWidget(io_card)

        option_card, option_layout = _build_card_section("转换选项", "目标格式决定最终瓦片文件类型，质量只对有损格式有效。")
        option_form = _build_form_layout()
        option_form.addRow("目标格式", self.target_format)
        option_form.addRow("源格式", self.source_format)
        option_form.addRow("输出质量", self.quality)
        option_layout.addLayout(option_form)
        left_column.addWidget(option_card)

        split_layout.addLayout(left_column, 7)

        guide_card, guide_layout = _build_card_section("转换说明", "适合把现有瓦片包统一整理成新的图片格式。")
        guide_layout.addWidget(
            _build_hint_list(
                [
                    "输入和输出都以 ZIP 瓦片包形式管理，便于分发和归档。",
                    "源格式留空时会自动识别，适合来源不完全统一的瓦片目录。",
                    "目标格式支持 png、jpg、jpeg、webp，方便兼顾清晰度与体积。",
                    "如果结果要继续发布服务，优先保持统一格式，减少后续兼容问题。",
                ]
            )
        )
        split_layout.addWidget(guide_card, 4)

        example_card, example_layout = _build_card_section("常见场景", "固定一组常用参数，减少来回尝试。")
        example_text = QtWidgets.QPlainTextEdit()
        example_text.setReadOnly(True)
        example_text.setMaximumHeight(140)
        example_text.setPlainText(
            "输入：tiles-source.zip\n"
            "目标格式：webp\n"
            "源格式：自动识别\n"
            "输出质量：90\n\n"
            "适用场景：把原有 png/jpg 混合瓦片统一转换成 webp，降低存储和传输体积。"
        )
        example_layout.addWidget(example_text)

        root_layout.addLayout(split_layout)
        root_layout.addWidget(example_card)
        root_layout.addWidget(_build_action_strip(self.run_button, self.status_label, button_text="开始转换"))
        root_layout.addStretch()

    def _bind_events(self) -> None:
        self.input_field.button.clicked.connect(self._choose_input_file)
        self.output_field.button.clicked.connect(self._choose_output_file)
        self.target_format.currentTextChanged.connect(self._sync_output_suggestion)
        self.run_button.clicked.connect(self._submit)

    def _choose_input_file(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "选择瓦片压缩包", "", "ZIP 压缩包 (*.zip);;所有文件 (*.*)")
        if path:
            self.input_field.setText(path)
            if not self.output_field.text():
                self._sync_output_suggestion()

    def _choose_output_file(self) -> None:
        suggested_name = suggested_tile_filename(self.target_format.currentText())
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "选择输出压缩包", suggested_name, "ZIP 压缩包 (*.zip);;所有文件 (*.*)")
        if path:
            self.output_field.setText(path)

    def _sync_output_suggestion(self) -> None:
        input_path = self.input_field.text()
        if not input_path:
            return
        self.output_field.setText(str(Path(input_path).with_name(suggested_tile_filename(self.target_format.currentText()))))

    def _submit(self) -> None:
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            input_path = self.input_field.text()
            if not input_path:
                raise ValueError("请选择瓦片压缩包。")

            output_path = self.output_field.text() or suggested_tile_filename(self.target_format.currentText())
            if Path(output_path).suffix.lower() != ".zip":
                output_path = str(Path(output_path).with_suffix(".zip"))

            form_data = {
                "target_format": self.target_format.currentText(),
                "quality": str(self.quality.value()),
            }
            selected_source = self.source_format.currentData()
            if selected_source:
                form_data["source_format"] = selected_source

            context = RequestContext(
                save_path=output_path,
                success_message=f"瓦片转换结果已保存到：{output_path}",
            )
            self._run_request(
                task=lambda: (
                    context,
                    upload_and_download(
                        base_url=base_url,
                        endpoint="/api/v1/tiles/convert",
                        upload_field="archive",
                        upload_path=input_path,
                        form_data=form_data,
                        fallback_filename=suggested_tile_filename(self.target_format.currentText()),
                    ),
                )
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _run_request(self, task: Callable[[], tuple[RequestContext, DownloadPayload]]) -> None:
        self.run_button.setEnabled(False)
        self.status_label.setText("请求处理中...")
        self._worker = WorkerThread(task, self)
        self._worker.succeeded.connect(self._handle_success)
        self._worker.failed.connect(self._handle_error)
        self._worker.finished.connect(self._handle_finished)
        self._worker.start()

    def _handle_success(self, result: object) -> None:
        context, payload = result
        assert isinstance(context, RequestContext)
        assert isinstance(payload, DownloadPayload)
        final_path = save_download(payload, context.save_path)
        self.status_label.setText(f"完成：{final_path}")
        self.window.append_log(context.success_message.replace(context.save_path, str(final_path)))

    def _handle_error(self, message: str) -> None:
        self.status_label.setText("执行失败")
        self.window.show_error(message)

    def _handle_finished(self) -> None:
        self.run_button.setEnabled(True)
        self._worker = None

class TileCompressionTab(QtWidgets.QWidget):
    def __init__(self, window: "DesktopWindow", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.window = window
        self._worker: WorkerThread | None = None

        self.input_field = FileField()
        self.output_field = FileField()
        self.mode_combo = QtWidgets.QComboBox()
        for label, value in TILE_COMPRESSION_MODES:
            self.mode_combo.addItem(label, value)
        self.source_format = QtWidgets.QComboBox()
        self.source_format.addItem("自动识别", "")
        for item in TILE_FORMATS:
            self.source_format.addItem(item, item)
        self.target_format = QtWidgets.QComboBox()
        for item in LOSSY_TILE_FORMATS:
            self.target_format.addItem(item, item)
        self.quality = QtWidgets.QSpinBox()
        self.quality.setRange(1, 100)
        self.quality.setValue(80)
        self.run_button = QtWidgets.QPushButton("开始压缩")
        self.status_label = QtWidgets.QLabel("等待执行")
        self.input_field.line_edit.setPlaceholderText("选择待压缩的瓦片包，例如 tiles.zip")
        self.output_field.line_edit.setPlaceholderText("选择压缩结果保存路径")

        self._build_ui()
        self._bind_events()
        self._update_mode_state()

    def _build_ui(self) -> None:
        root_layout = _wrap_scroll_content(self)

        split_layout = QtWidgets.QHBoxLayout()
        split_layout.setSpacing(16)

        left_column = QtWidgets.QVBoxLayout()
        left_column.setSpacing(16)

        io_card, io_layout = _build_card_section("输入与输出", "压缩保持 ZIP 结果，方便继续传输、归档和发布。")
        io_form = _build_form_layout()
        io_form.addRow("输入压缩包", self.input_field)
        io_form.addRow("输出文件", self.output_field)
        io_layout.addLayout(io_form)
        left_column.addWidget(io_card)

        mode_card, mode_layout = _build_card_section("压缩参数", "根据目标用途在归档、无损和有损之间选择。")
        mode_form = _build_form_layout()
        mode_form.addRow("压缩模式", self.mode_combo)
        mode_form.addRow("源格式", self.source_format)
        mode_form.addRow("有损输出格式", self.target_format)
        mode_form.addRow("有损质量", self.quality)
        mode_layout.addLayout(mode_form)
        left_column.addWidget(mode_card)

        split_layout.addLayout(left_column, 7)

        guide_card, guide_layout = _build_card_section("模式说明", "不同模式对应不同的体积和画质取舍。")
        guide_layout.addWidget(
            _build_hint_list(
                [
                    "单文件归档：保持原始瓦片，只做打包，适合快速交付。",
                    "无损压缩：尽量减小体积，同时避免画质损失，适合基础底图。",
                    "有损压缩：体积最小，但会损失部分细节，适合影像类瓦片。",
                    "选择有损模式时，建议优先使用 webp，通常能兼顾画质和压缩率。",
                ]
            )
        )
        split_layout.addWidget(guide_card, 4)

        example_card, example_layout = _build_card_section("推荐搭配", "按照常见场景给出一组更稳妥的参数组合。")
        example_text = QtWidgets.QPlainTextEdit()
        example_text.setReadOnly(True)
        example_text.setMaximumHeight(140)
        example_text.setPlainText(
            "归档交付：单文件归档\n"
            "公开服务：有损压缩 + webp + 80\n"
            "精细制图：无损压缩\n\n"
            "如果你后面还要继续二次处理，优先保留无损结果。"
        )
        example_layout.addWidget(example_text)

        root_layout.addLayout(split_layout)
        root_layout.addWidget(example_card)
        root_layout.addWidget(_build_action_strip(self.run_button, self.status_label, button_text="开始压缩"))
        root_layout.addStretch()

    def _bind_events(self) -> None:
        self.input_field.button.clicked.connect(self._choose_input_file)
        self.output_field.button.clicked.connect(self._choose_output_file)
        self.mode_combo.currentIndexChanged.connect(self._update_mode_state)
        self.target_format.currentTextChanged.connect(self._sync_output_suggestion)
        self.run_button.clicked.connect(self._submit)

    def _choose_input_file(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "选择瓦片压缩包", "", "ZIP 压缩包 (*.zip);;所有文件 (*.*)")
        if path:
            self.input_field.setText(path)
            if not self.output_field.text():
                self._sync_output_suggestion()

    def _choose_output_file(self) -> None:
        suggested_name = self._suggested_filename()
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "选择输出文件", suggested_name, "ZIP 压缩包 (*.zip);;所有文件 (*.*)")
        if path:
            self.output_field.setText(path)

    def _update_mode_state(self) -> None:
        is_lossy = self.mode_combo.currentData() == "lossy"
        self.target_format.setEnabled(is_lossy)
        self.quality.setEnabled(is_lossy)
        self._sync_output_suggestion()

    def _sync_output_suggestion(self) -> None:
        input_path = self.input_field.text()
        if not input_path:
            return
        self.output_field.setText(str(Path(input_path).with_name(self._suggested_filename())))

    def _suggested_filename(self) -> str:
        mode = str(self.mode_combo.currentData())
        if mode == "lossy":
            return f"tiles-{mode}-{self.target_format.currentText()}.zip"
        return f"tiles-{mode}.zip"

    def _submit(self) -> None:
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            input_path = self.input_field.text()
            if not input_path:
                raise ValueError("请选择瓦片压缩包。")

            output_path = self.output_field.text() or self._suggested_filename()
            if Path(output_path).suffix.lower() != ".zip":
                output_path = str(Path(output_path).with_suffix(".zip"))

            form_data = {
                "mode": str(self.mode_combo.currentData()),
            }
            selected_source = self.source_format.currentData()
            if selected_source:
                form_data["source_format"] = selected_source
            if self.mode_combo.currentData() == "lossy":
                form_data["target_format"] = self.target_format.currentText()
                form_data["quality"] = str(self.quality.value())

            context = RequestContext(
                save_path=output_path,
                success_message=f"瓦片压缩结果已保存到：{output_path}",
            )
            self._run_request(
                task=lambda: (
                    context,
                    upload_and_download(
                        base_url=base_url,
                        endpoint="/api/v1/tiles/compress",
                        upload_field="archive",
                        upload_path=input_path,
                        form_data=form_data,
                        fallback_filename=self._suggested_filename(),
                    ),
                )
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _run_request(self, task: Callable[[], tuple[RequestContext, DownloadPayload]]) -> None:
        self.run_button.setEnabled(False)
        self.status_label.setText("请求处理中...")
        self._worker = WorkerThread(task, self)
        self._worker.succeeded.connect(self._handle_success)
        self._worker.failed.connect(self._handle_error)
        self._worker.finished.connect(self._handle_finished)
        self._worker.start()

    def _handle_success(self, result: object) -> None:
        context, payload = result
        assert isinstance(context, RequestContext)
        assert isinstance(payload, DownloadPayload)
        final_path = save_download(payload, context.save_path)
        self.status_label.setText(f"完成：{final_path}")
        self.window.append_log(context.success_message.replace(context.save_path, str(final_path)))

    def _handle_error(self, message: str) -> None:
        self.status_label.setText("执行失败")
        self.window.show_error(message)

    def _handle_finished(self) -> None:
        self.run_button.setEnabled(True)
        self._worker = None

class TileSliceTab(QtWidgets.QWidget):
    def __init__(self, window: "DesktopWindow", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.window = window
        self._worker: WorkerThread | None = None

        self.input_field = FileField()
        self.output_field = FileField()
        self.output_mode = QtWidgets.QComboBox()
        self.output_mode.addItem("SQLite 数据库", "sqlite")
        self.output_mode.addItem("本地文件夹 (z/x/y)", "directory")
        self.tile_format = QtWidgets.QComboBox()
        self.tile_format.addItems(TILE_FORMATS)
        self.tile_scheme = QtWidgets.QComboBox()
        for label, value in TILE_SCHEMES:
            self.tile_scheme.addItem(label, value)
        self.min_zoom = QtWidgets.QSpinBox()
        self.min_zoom.setRange(0, 22)
        self.min_zoom.setValue(0)
        self.max_zoom = QtWidgets.QSpinBox()
        self.max_zoom.setRange(0, 22)
        self.max_zoom.setValue(4)
        self.tile_size = QtWidgets.QSpinBox()
        self.tile_size.setRange(64, 1024)
        self.tile_size.setSingleStep(64)
        self.tile_size.setValue(256)
        self.quality = QtWidgets.QSpinBox()
        self.quality.setRange(1, 100)
        self.quality.setValue(90)
        self.threads = QtWidgets.QSpinBox()
        self.threads.setRange(1, 32)
        self.threads.setValue(4)
        self.run_button = QtWidgets.QPushButton("开始切片")
        self.status_label = QtWidgets.QLabel("等待执行")

        self._build_ui()
        self._bind_events()

    def _build_ui(self) -> None:
        root_layout = _wrap_scroll_content(self)

        split_layout = QtWidgets.QHBoxLayout()
        split_layout.setSpacing(16)

        left_column = QtWidgets.QVBoxLayout()
        left_column.setSpacing(16)

        input_card, input_layout = _build_card_section("输入与输出", "先确定地理栅格、输出模式和落盘位置。")
        input_form = _build_form_layout()
        input_form.addRow("输入栅格文件", self.input_field)
        input_form.addRow("输出模式", self.output_mode)
        input_form.addRow("输出位置", self.output_field)
        input_layout.addLayout(input_form)
        left_column.addWidget(input_card)

        parameter_card, parameter_layout = _build_card_section("切片参数", "统一控制瓦片格式、层级范围和执行性能。")
        parameter_form = _build_form_layout()
        parameter_form.addRow("瓦片格式", self.tile_format)
        parameter_form.addRow("瓦片类型", self.tile_scheme)
        parameter_form.addRow("最小层级", self.min_zoom)
        parameter_form.addRow("最大层级", self.max_zoom)
        parameter_form.addRow("瓦片大小", self.tile_size)
        parameter_form.addRow("输出质量", self.quality)
        parameter_form.addRow("并发线程", self.threads)
        parameter_layout.addLayout(parameter_form)
        left_column.addWidget(parameter_card)

        split_layout.addLayout(left_column, 7)

        guide_card, guide_layout = _build_card_section("切片说明", "切片输出支持真正的地理瓦片工作流。")
        guide_layout.addWidget(
            _build_hint_list(
                [
                    "输入必须是带地理参考的 tif/tiff/img，系统会统一切到 Web Mercator。",
                    "输出模式支持 SQLite 瓦片库，或直接生成本地 z/x/y 文件夹。",
                    "瓦片类型支持 Google XYZ 与 TMS，两者只影响 y 轴编号方式。",
                    "如果源数据已经带透明通道，会自动复用，不会重复叠加 alpha。",
                ]
            )
        )
        split_layout.addWidget(guide_card, 4)

        root_layout.addLayout(split_layout)
        root_layout.addWidget(_build_action_strip(self.run_button, self.status_label, button_text="开始切片"))
        root_layout.addStretch()

    def _bind_events(self) -> None:
        self.input_field.button.clicked.connect(self._choose_input_file)
        self.output_field.button.clicked.connect(self._choose_output_file)
        self.output_mode.currentIndexChanged.connect(self._sync_output_suggestion)
        self.tile_format.currentTextChanged.connect(self._sync_output_suggestion)
        self.run_button.clicked.connect(self._submit)

    def _choose_input_file(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "选择地理栅格文件", "", GEOSPATIAL_RASTER_FILE_FILTER)
        if path:
            self.input_field.setText(path)
            if not self.output_field.text():
                self._sync_output_suggestion()

    def _choose_output_file(self) -> None:
        suggested_name = self._suggested_filename()
        if str(self.output_mode.currentData()) == "directory":
            current_output = self.output_field.text().strip()
            start_dir = str(Path(current_output).parent) if current_output else str(Path.cwd())
            selected_dir = QtWidgets.QFileDialog.getExistingDirectory(self, "选择输出目录的父目录", start_dir)
            if selected_dir:
                folder_name = Path(current_output).name if current_output else suggested_name
                self.output_field.setText(str(Path(selected_dir) / folder_name))
            return

        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "选择输出瓦片库",
            suggested_name,
            "SQLite 数据库 (*.sqlite);;所有文件 (*.*)",
        )
        if path:
            self.output_field.setText(path)

    def _suggested_filename(self) -> str:
        input_path = self.input_field.text() or "tiles"
        stem = f"{Path(input_path).stem}-tiles-{self.tile_format.currentText()}"
        if str(self.output_mode.currentData()) == "directory":
            return stem
        return f"{stem}.sqlite"

    def _sync_output_suggestion(self) -> None:
        input_path = self.input_field.text()
        if not input_path:
            return
        self.output_field.setText(str(Path(input_path).with_name(self._suggested_filename())))

    def _submit(self) -> None:
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            input_path = self.input_field.text()
            if not input_path:
                raise ValueError("请选择输入栅格文件。")
            if self.max_zoom.value() < self.min_zoom.value():
                raise ValueError("最大层级不能小于最小层级。")

            output_mode = str(self.output_mode.currentData())
            output_path = self.output_field.text() or self._suggested_filename()
            if output_mode == "sqlite" and Path(output_path).suffix.lower() != ".sqlite":
                output_path = str(Path(output_path).with_suffix(".sqlite"))

            form_data = {
                "min_zoom": str(self.min_zoom.value()),
                "max_zoom": str(self.max_zoom.value()),
                "tile_format": self.tile_format.currentText(),
                "tile_scheme": str(self.tile_scheme.currentData()),
                "output_mode": output_mode,
                "tile_size": str(self.tile_size.value()),
                "quality": str(self.quality.value()),
                "threads": str(self.threads.value()),
            }
            success_message = (
                f"地图切片 SQLite 数据库已保存到：{output_path}"
                if output_mode == "sqlite"
                else f"地图切片目录已生成到：{output_path}"
            )
            context = RequestContext(
                save_path=output_path,
                success_message=success_message,
                extract_zip_to_dir=(output_mode == "directory"),
            )
            self._run_request(
                task=lambda: (
                    context,
                    upload_and_download(
                        base_url=base_url,
                        endpoint="/api/v1/tiles/slice",
                        upload_field="input_file",
                        upload_path=input_path,
                        form_data=form_data,
                        fallback_filename=f"{Path(input_path).stem}-tiles-{self.tile_format.currentText()}.zip"
                        if output_mode == "directory"
                        else self._suggested_filename(),
                    ),
                )
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _run_request(self, task: Callable[[], tuple[RequestContext, DownloadPayload]]) -> None:
        self.run_button.setEnabled(False)
        self.status_label.setText("请求处理中...")
        self._worker = WorkerThread(task, self)
        self._worker.succeeded.connect(self._handle_success)
        self._worker.failed.connect(self._handle_error)
        self._worker.finished.connect(self._handle_finished)
        self._worker.start()

    def _handle_success(self, result: object) -> None:
        context, payload = result
        assert isinstance(context, RequestContext)
        assert isinstance(payload, DownloadPayload)
        if context.extract_zip_to_dir:
            final_path = extract_download_archive(payload, context.save_path)
        else:
            final_path = save_download(payload, context.save_path)
        self.status_label.setText(f"完成：{final_path}")
        self.window.append_log(context.success_message.replace(context.save_path, str(final_path)))

    def _handle_error(self, message: str) -> None:
        self.status_label.setText("执行失败")
        self.window.show_error(message)

    def _handle_finished(self) -> None:
        self.run_button.setEnabled(True)
        self._worker = None

class MapMergeTab(QtWidgets.QWidget):
    def __init__(self, window: "DesktopWindow", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.window = window
        self._worker: WorkerThread | None = None

        self.mode_combo = QtWidgets.QComboBox()
        self.mode_combo.addItem("栅格合并", "raster")
        self.mode_combo.addItem("瓦片合并", "tile")
        self.file_list = QtWidgets.QListWidget()
        self.add_files_button = QtWidgets.QPushButton("添加文件")
        self.clear_files_button = QtWidgets.QPushButton("清空列表")
        self.output_field = FileField()
        self.raster_mode_combo = QtWidgets.QComboBox()
        for label, value in RASTER_MERGE_MODES:
            self.raster_mode_combo.addItem(label, value)
        self.output_format = QtWidgets.QComboBox()
        self.output_format.addItems(RASTER_OUTPUT_FORMATS)
        self.columns = QtWidgets.QSpinBox()
        self.columns.setRange(0, 12)
        self.columns.setValue(0)
        self.quality = QtWidgets.QSpinBox()
        self.quality.setRange(1, 100)
        self.quality.setValue(90)
        self.run_button = QtWidgets.QPushButton("开始合并")
        self.status_label = QtWidgets.QLabel("等待执行")
        self.detail_output = QtWidgets.QPlainTextEdit()
        self.detail_output.setReadOnly(True)

        self._build_ui()
        self._bind_events()
        self._update_mode_state()

    def _build_ui(self) -> None:
        root_layout = _wrap_scroll_content(self)

        top_split = QtWidgets.QHBoxLayout()
        top_split.setSpacing(16)

        left_column = QtWidgets.QVBoxLayout()
        left_column.setSpacing(16)

        source_card, source_layout = _build_card_section("输入源", "栅格合并支持多张图像，瓦片合并支持多个 zip 数据集。")
        file_actions = QtWidgets.QHBoxLayout()
        file_actions.addWidget(self.add_files_button)
        file_actions.addWidget(self.clear_files_button)
        file_actions.addStretch()
        self.file_list.setMinimumHeight(220)
        source_layout.addLayout(file_actions)
        source_layout.addWidget(self.file_list)
        left_column.addWidget(source_card)

        option_card, option_layout = _build_card_section("合并参数", "根据当前模式自动切换有效参数。")
        option_form = _build_form_layout()
        option_form.addRow("合并类型", self.mode_combo)
        option_form.addRow("输出文件", self.output_field)
        option_form.addRow("栅格合并方式", self.raster_mode_combo)
        option_form.addRow("栅格输出格式", self.output_format)
        option_form.addRow("网格列数", self.columns)
        option_form.addRow("输出质量", self.quality)
        option_layout.addLayout(option_form)
        left_column.addWidget(option_card)

        top_split.addLayout(left_column, 7)

        result_card, result_layout = _build_card_section("结果与说明", "右侧固定展示合并结果摘要，方便快速判断输出是否符合预期。")
        result_layout.addWidget(
            _build_hint_list(
                [
                    "栅格合并会生成单个图片文件，并支持弹出结果预览。",
                    "瓦片合并会生成一个新的 zip 数据集，冲突瓦片以后者覆盖前者。",
                    "输出文件名会根据当前模式自动建议，你也可以手动修改。",
                ]
            )
        )
        result_layout.addWidget(QtWidgets.QLabel("结果信息"))
        self.detail_output.setMinimumHeight(250)
        result_layout.addWidget(self.detail_output, stretch=1)
        top_split.addWidget(result_card, 4)

        root_layout.addLayout(top_split)
        root_layout.addWidget(_build_action_strip(self.run_button, self.status_label, button_text="开始合并"))
        root_layout.addStretch()

    def _bind_events(self) -> None:
        self.add_files_button.clicked.connect(self._choose_input_files)
        self.clear_files_button.clicked.connect(self._clear_files)
        self.output_field.button.clicked.connect(self._choose_output_file)
        self.mode_combo.currentIndexChanged.connect(self._update_mode_state)
        self.output_format.currentTextChanged.connect(self._sync_output_suggestion)
        self.run_button.clicked.connect(self._submit)

    def _choose_input_files(self) -> None:
        if self._current_mode() == "raster":
            paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "选择栅格文件", "", RASTER_FILE_FILTER)
        else:
            paths, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "选择瓦片压缩包", "", "ZIP 压缩包 (*.zip);;所有文件 (*.*)")
        if not paths:
            return
        self.file_list.clear()
        for path in paths:
            self.file_list.addItem(path)
        if not self.output_field.text():
            self._sync_output_suggestion()

    def _clear_files(self) -> None:
        self.file_list.clear()
        self.detail_output.clear()
        self.status_label.setText("等待执行")

    def _choose_output_file(self) -> None:
        suggested_name = self._suggested_filename()
        if self._current_mode() == "tile":
            selected_path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self,
                "选择合并结果",
                suggested_name,
                "ZIP 压缩包 (*.zip);;所有文件 (*.*)",
            )
        else:
            suffix = Path(suggested_name).suffix.lower()
            if suffix in {".jpg", ".jpeg"}:
                file_filter = "JPEG 文件 (*.jpg *.jpeg);;所有文件 (*.*)"
            elif suffix in {".tif", ".tiff"}:
                file_filter = "TIFF 文件 (*.tif *.tiff);;所有文件 (*.*)"
            elif suffix == ".webp":
                file_filter = "WEBP 文件 (*.webp);;所有文件 (*.*)"
            else:
                file_filter = "PNG 文件 (*.png);;所有文件 (*.*)"
            selected_path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "选择合并结果", suggested_name, file_filter)
        if selected_path:
            self.output_field.setText(selected_path)

    def _current_mode(self) -> str:
        return str(self.mode_combo.currentData())

    def _suggested_filename(self) -> str:
        if self._current_mode() == "tile":
            return "tiles-merged.zip"
        suffix = ".jpg" if self.output_format.currentText() == "jpg" else f".{self.output_format.currentText()}"
        if self.output_format.currentText() == "tiff":
            suffix = ".tiff"
        return f"raster-merged{suffix}"

    def _sync_output_suggestion(self) -> None:
        if self.file_list.count() == 0:
            return
        first_item = self.file_list.item(0)
        assert first_item is not None
        base_name = Path(first_item.text()).stem
        if self._current_mode() == "tile":
            filename = "tiles-merged.zip"
        else:
            suffix = ".jpg" if self.output_format.currentText() == "jpg" else f".{self.output_format.currentText()}"
            if self.output_format.currentText() == "tiff":
                suffix = ".tiff"
            filename = f"{base_name}-merged{suffix}"
        self.output_field.setText(str(Path(first_item.text()).with_name(filename)))

    def _update_mode_state(self) -> None:
        is_raster = self._current_mode() == "raster"
        self.raster_mode_combo.setEnabled(is_raster)
        self.output_format.setEnabled(is_raster)
        self.columns.setEnabled(is_raster)
        self.quality.setEnabled(is_raster)
        self._sync_output_suggestion()

    def _selected_files(self) -> list[str]:
        return [self.file_list.item(index).text() for index in range(self.file_list.count())]

    def _submit(self) -> None:
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            files = self._selected_files()
            if not files:
                raise ValueError("请先添加要合并的文件。")

            output_path = self.output_field.text() or self._suggested_filename()
            if self._current_mode() == "tile" and Path(output_path).suffix.lower() != ".zip":
                output_path = str(Path(output_path).with_suffix(".zip"))
            if self._current_mode() == "raster":
                desired_suffix = ".tiff" if self.output_format.currentText() == "tiff" else f".{self.output_format.currentText()}"
                if Path(output_path).suffix.lower() != desired_suffix:
                    output_path = str(Path(output_path).with_suffix(desired_suffix))

            current_mode = self._current_mode()
            raster_mode = str(self.raster_mode_combo.currentData())
            output_format = self.output_format.currentText()
            column_count = self.columns.value()
            quality = self.quality.value()
            context = RequestContext(
                save_path=output_path,
                success_message=f"地图合并结果已保存到：{output_path}",
            )
            self._run_request(
                task=lambda: (
                    context,
                    self._execute_merge_request(
                        base_url,
                        files,
                        merge_type=current_mode,
                        raster_mode=raster_mode,
                        output_format=output_format,
                        columns=column_count,
                        quality=quality,
                    ),
                )
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _execute_merge_request(
        self,
        base_url: str,
        files: list[str],
        *,
        merge_type: str,
        raster_mode: str,
        output_format: str,
        columns: int,
        quality: int,
    ) -> DownloadPayload:
        if merge_type == "raster":
            prepared = prepare_bundle_upload(
                files,
                prefix="map-data-converter-raster-merge-bundle",
                archive_name="raster-merge-input.zip",
            )
            try:
                payload = upload_and_download(
                    base_url=base_url,
                    endpoint="/api/v1/raster/merge",
                    upload_field="archive",
                    upload_path=prepared.path,
                    form_data={
                        "mode": raster_mode,
                        "output_format": output_format,
                        "columns": str(columns),
                        "quality": str(quality),
                    },
                    fallback_filename=self._suggested_filename(),
                )
            finally:
                if prepared.cleanup_dir:
                    shutil.rmtree(prepared.cleanup_dir, ignore_errors=True)
            return payload

        prepared = prepare_bundle_upload(
            files,
            prefix="map-data-converter-tile-merge-bundle",
            archive_name="tile-merge-input.zip",
        )
        try:
            payload = upload_and_download(
                base_url=base_url,
                endpoint="/api/v1/tiles/merge",
                upload_field="archive",
                upload_path=prepared.path,
                form_data={},
                fallback_filename="tiles-merged.zip",
            )
        finally:
            if prepared.cleanup_dir:
                shutil.rmtree(prepared.cleanup_dir, ignore_errors=True)
        return payload

    def _run_request(self, task: Callable[[], tuple[RequestContext, DownloadPayload]]) -> None:
        self.setEnabled(False)
        self.run_button.setEnabled(False)
        self.status_label.setText("请求处理中...")
        self._worker = WorkerThread(task, self)
        self._worker.succeeded.connect(self._handle_success)
        self._worker.failed.connect(self._handle_error)
        self._worker.finished.connect(self._handle_finished)
        self._worker.start()

    def _handle_success(self, result: object) -> None:
        context, payload = result
        assert isinstance(context, RequestContext)
        assert isinstance(payload, DownloadPayload)
        final_path = save_download(payload, context.save_path)
        self.status_label.setText(f"完成：{final_path}")
        self.window.append_log(context.success_message.replace(context.save_path, str(final_path)))

        if final_path.suffix.lower() == ".zip":
            self._show_tile_merge_manifest(payload.content, final_path)
            return

        self.detail_output.setPlainText(
            json.dumps(
                {
                    "output": str(final_path),
                    "size_bytes": len(payload.content),
                    "content_type": payload.content_type,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        pixmap = build_raster_preview_pixmap(payload.content)
        dialog = RasterPreviewDialog(
            title=f"合并结果预览 - {final_path.name}",
            pixmap=pixmap,
            metadata_text=self.detail_output.toPlainText(),
            parent=self.window,
        )
        dialog.exec_()

    def _show_tile_merge_manifest(self, content: bytes, final_path: Path) -> None:
        manifest: dict[str, object] = {
            "output": str(final_path),
            "content_type": "application/zip",
        }
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if "manifest.json" in archive.namelist():
                manifest.update(json.loads(archive.read("manifest.json").decode("utf-8")))
        self.detail_output.setPlainText(json.dumps(manifest, ensure_ascii=False, indent=2))

    def _handle_error(self, message: str) -> None:
        self.status_label.setText("执行失败")
        self.window.show_error(message)

    def _handle_finished(self) -> None:
        self.setEnabled(True)
        self.run_button.setEnabled(True)
        self._worker = None

class ServicePublishTab(QtWidgets.QWidget):
    def __init__(self, window: "DesktopWindow", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.window = window
        self.services: list[dict[str, object]] = []
        self._worker: WorkerThread | None = None
        self._success_handler: Callable[[object], None] | None = None

        self.archive_field = FileField()
        self.service_name = QtWidgets.QLineEdit()
        self.publish_button = QtWidgets.QPushButton("发布服务")
        self.refresh_button = QtWidgets.QPushButton("刷新列表")
        self.detail_button = QtWidgets.QPushButton("查看详情")
        self.preview_button = QtWidgets.QPushButton("预览服务")
        self.copy_url_button = QtWidgets.QPushButton("复制服务地址")
        self.delete_button = QtWidgets.QPushButton("删除服务")
        self.status_label = QtWidgets.QLabel("等待执行")
        self.table = QtWidgets.QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["服务ID", "名称", "来源", "缩放范围", "格式", "瓦片数", "发布时间"])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.detail_output = QtWidgets.QPlainTextEdit()
        self.detail_output.setReadOnly(True)
        self.preview_url_output = QtWidgets.QLineEdit()
        self.preview_url_output.setReadOnly(True)
        self.preview_url_output.setPlaceholderText("当前服务的预览地址会显示在这里")
        self.map_preview = TileMapPreviewWidget()
        self.zoom_out_button = QtWidgets.QPushButton("缩小")
        self.zoom_in_button = QtWidgets.QPushButton("放大")
        self.reset_view_button = QtWidgets.QPushButton("重置视图")
        self.zoom_label = QtWidgets.QLabel("层级 -")
        self.zoom_label.setObjectName("HintText")

        self._build_ui()
        self._bind_events()
        self._sync_action_state()
        self._reset_preview_panel()

    def _build_ui(self) -> None:
        root_layout = _wrap_scroll_content(self)

        top_split = QtWidgets.QHBoxLayout()
        top_split.setSpacing(16)

        left_column = QtWidgets.QVBoxLayout()
        left_column.setSpacing(16)

        publish_card, publish_layout = _build_card_section("发布源", "支持发布 zip 瓦片包和 sqlite 瓦片库。")
        publish_form = _build_form_layout()
        publish_form.addRow("发布源文件", self.archive_field)
        publish_form.addRow("服务名称", self.service_name)
        publish_layout.addLayout(publish_form)

        action_layout = QtWidgets.QHBoxLayout()
        action_layout.addWidget(self.refresh_button)
        action_layout.addStretch()
        publish_layout.addLayout(action_layout)
        left_column.addWidget(publish_card)

        list_card, list_layout = _build_card_section("已发布服务", "选择一条服务后，可查看详情、复制地址、预览和删除。")
        secondary_actions = QtWidgets.QHBoxLayout()
        secondary_actions.addWidget(self.detail_button)
        secondary_actions.addWidget(self.preview_button)
        secondary_actions.addWidget(self.copy_url_button)
        secondary_actions.addWidget(self.delete_button)
        secondary_actions.addStretch()
        self.table.setMinimumHeight(260)
        list_layout.addLayout(secondary_actions)
        list_layout.addWidget(self.table)
        left_column.addWidget(list_card)

        top_split.addLayout(left_column, 7)

        right_column = QtWidgets.QVBoxLayout()
        right_column.setSpacing(16)

        preview_card, preview_layout = _build_card_section("服务预览", "发布成功后，可以直接在当前页面查看一张示例瓦片。")
        preview_layout.addWidget(
            _build_hint_list(
                [
                    "zip 发布适合传统 z/x/y 瓦片数据集。",
                    "sqlite 发布适合单文件离线瓦片库，系统会自动展开成可服务的 XYZ 目录。",
                    "预览服务会拉取示例瓦片，并直接显示在右侧预览区。",
                ]
            )
        )
        preview_toolbar = QtWidgets.QHBoxLayout()
        preview_toolbar.setSpacing(10)
        preview_toolbar.addWidget(self.zoom_out_button)
        preview_toolbar.addWidget(self.zoom_in_button)
        preview_toolbar.addWidget(self.reset_view_button)
        preview_toolbar.addStretch()
        preview_toolbar.addWidget(self.zoom_label)

        preview_layout.addLayout(preview_toolbar)
        preview_layout.addWidget(QtWidgets.QLabel("预览地址"))
        preview_layout.addWidget(self.preview_url_output)
        preview_layout.addWidget(self.map_preview)
        right_column.addWidget(preview_card)

        detail_card, detail_layout = _build_card_section("服务详情", "这里会显示当前选中服务的元数据、URL 模板和预览地址。")
        self.detail_output.setMinimumHeight(240)
        detail_layout.addWidget(self.detail_output)
        right_column.addWidget(detail_card)

        top_split.addLayout(right_column, 4)

        root_layout.addLayout(top_split)
        root_layout.addWidget(_build_action_strip(self.publish_button, self.status_label, button_text="发布服务"))
        root_layout.addStretch()

    def _bind_events(self) -> None:
        self.archive_field.button.clicked.connect(self._choose_archive)
        self.publish_button.clicked.connect(self._publish_service)
        self.refresh_button.clicked.connect(self.refresh_services)
        self.detail_button.clicked.connect(self._load_service_detail)
        self.preview_button.clicked.connect(self._preview_service)
        self.copy_url_button.clicked.connect(self._copy_service_url)
        self.delete_button.clicked.connect(self._delete_service)
        self.table.itemSelectionChanged.connect(self._sync_action_state)
        self.zoom_in_button.clicked.connect(self.map_preview.zoom_in)
        self.zoom_out_button.clicked.connect(self.map_preview.zoom_out)
        self.reset_view_button.clicked.connect(self.map_preview.reset_view)
        self.map_preview.zoomChanged.connect(self._update_zoom_label)
        self.map_preview.statusChanged.connect(self._update_preview_status)

    def _choose_archive(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "选择发布源文件",
            "",
            "瓦片源文件 (*.zip *.sqlite);;ZIP 压缩包 (*.zip);;SQLite 数据库 (*.sqlite);;所有文件 (*.*)",
        )
        if path:
            self.archive_field.setText(path)
            if not self.service_name.text().strip():
                self.service_name.setText(Path(path).stem)

    def _publish_service(self) -> None:
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            archive_path = self.archive_field.text()
            if not archive_path:
                raise ValueError("请选择要发布的瓦片压缩包。")
            self._run_task(
                task=lambda: upload_file_and_get_json(
                    base_url=base_url,
                    endpoint="/api/v1/services/publish",
                    upload_field="archive",
                    upload_path=archive_path,
                    form_data={"service_name": self.service_name.text().strip()},
                ),
                success_handler=self._handle_publish_success,
                busy_text="正在发布地图服务...",
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _preview_service(self) -> None:
        service = self._selected_service()
        if service is None:
            self.window.show_error("请先选择一条服务。")
            return
        if not service.get("url_template"):
            self.window.show_error("当前服务没有可用的地图地址模板。")
            return
        self._update_preview_metadata(service, reset_view=True)
        self.detail_output.setPlainText(json.dumps(service, ensure_ascii=False, indent=2))
        self.status_label.setText("已加载地图预览")

    def refresh_services(self) -> None:
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            self._run_task(
                task=lambda: request_json(base_url=base_url, endpoint="/api/v1/services", params=None),
                success_handler=self._handle_services_success,
                busy_text="正在查询地图服务...",
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _load_service_detail(self) -> None:
        service = self._selected_service()
        if service is None:
            self.window.show_error("请先选择一条服务。")
            return
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            service_id = str(service["service_id"])
            self._run_task(
                task=lambda: request_json(base_url=base_url, endpoint=f"/api/v1/services/{service_id}", params=None),
                success_handler=self._handle_detail_success,
                busy_text="正在读取服务详情...",
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _copy_service_url(self) -> None:
        service = self._selected_service()
        if service is None:
            self.window.show_error("请先选择一条服务。")
            return
        detail = service.get("url_template") or service.get("explicit_url_template")
        if not detail:
            self.window.show_error("当前服务没有可复制的地址模板。")
            return
        QtWidgets.QApplication.clipboard().setText(str(detail))
        self.status_label.setText("已复制服务地址模板")
        self.window.append_log(f"已复制服务地址模板：{detail}")

    def _delete_service(self) -> None:
        service = self._selected_service()
        if service is None:
            self.window.show_error("请先选择一条服务。")
            return
        answer = QtWidgets.QMessageBox.question(
            self,
            "确认删除",
            f"确定删除服务 “{service.get('name', service.get('service_id', ''))}” 吗？",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if answer != QtWidgets.QMessageBox.Yes:
            return
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            service_id = str(service["service_id"])
            self._run_task(
                task=lambda: delete_json(base_url=base_url, endpoint=f"/api/v1/services/{service_id}"),
                success_handler=self._handle_delete_success,
                busy_text="正在删除地图服务...",
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _run_task(
        self,
        *,
        task: Callable[[], object],
        success_handler: Callable[[object], None],
        busy_text: str,
    ) -> None:
        self.setEnabled(False)
        self.status_label.setText(busy_text)
        self._success_handler = success_handler
        self._worker = WorkerThread(task, self)
        self._worker.succeeded.connect(self._handle_worker_success)
        self._worker.failed.connect(self._handle_worker_error)
        self._worker.finished.connect(self._handle_worker_finished)
        self._worker.start()

    def _handle_worker_success(self, payload: object) -> None:
        if self._success_handler is not None:
            self._success_handler(payload)

    def _handle_worker_error(self, message: str) -> None:
        self.status_label.setText("执行失败")
        self.window.show_error(message)

    def _handle_worker_finished(self) -> None:
        self.setEnabled(True)
        self._success_handler = None
        self._worker = None
        self._sync_action_state()

    def _handle_publish_success(self, payload: object) -> None:
        assert isinstance(payload, dict)
        service_id = str(payload.get("service_id", ""))
        self.services = [service for service in self.services if str(service.get("service_id")) != service_id]
        self.services.insert(0, payload)
        self._populate_table()
        self.detail_output.setPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        self._update_preview_metadata(payload)
        self.status_label.setText("发布完成")
        self.window.append_log(f"已发布地图服务：{payload.get('name', payload.get('service_id', '未知服务'))}")

    def _handle_services_success(self, payload: object) -> None:
        assert isinstance(payload, dict)
        items = payload.get("items", [])
        self.services = items if isinstance(items, list) else []
        self._populate_table()
        self.detail_output.setPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        if not self.services:
            self._reset_preview_panel()
        self.status_label.setText(f"查询完成，共 {payload.get('total', len(self.services))} 条")

    def _handle_detail_success(self, payload: object) -> None:
        assert isinstance(payload, dict)
        self.detail_output.setPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        self._update_preview_metadata(payload)
        self.status_label.setText("读取完成")

    def _handle_delete_success(self, payload: object) -> None:
        assert isinstance(payload, dict)
        deleted_id = str(payload.get("service_id", ""))
        self.services = [service for service in self.services if str(service.get("service_id")) != deleted_id]
        self._populate_table()
        self.detail_output.setPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        self._reset_preview_panel()
        self.status_label.setText("删除完成")
        self.window.append_log(f"已删除地图服务：{payload.get('name', deleted_id)}")

    def _populate_table(self) -> None:
        self.table.setRowCount(len(self.services))
        for row_index, service in enumerate(self.services):
            zoom_levels = service.get("zoom_levels", [])
            if isinstance(zoom_levels, list) and zoom_levels:
                zoom_text = f"{min(int(level) for level in zoom_levels)} - {max(int(level) for level in zoom_levels)}"
            else:
                zoom_text = "-"
            formats = service.get("formats", [])
            values = [
                str(service.get("service_id", "")),
                str(service.get("name", "")),
                str(service.get("source_type", "")),
                zoom_text,
                ",".join(str(item) for item in formats) if isinstance(formats, list) else str(formats),
                str(service.get("tile_count", "")),
                str(service.get("created_at", "")),
            ]
            for column, value in enumerate(values):
                self.table.setItem(row_index, column, QtWidgets.QTableWidgetItem(value))
        self.table.resizeColumnsToContents()
        self._sync_action_state()

    def _selected_service(self) -> dict[str, object] | None:
        selection_model = self.table.selectionModel()
        if selection_model is None:
            return None
        selected_rows = selection_model.selectedRows()
        if len(selected_rows) != 1:
            return None
        row = selected_rows[0].row()
        if not (0 <= row < len(self.services)):
            return None
        return self.services[row]

    def _sync_action_state(self) -> None:
        has_selection = self._selected_service() is not None
        self.detail_button.setEnabled(has_selection)
        self.preview_button.setEnabled(has_selection)
        self.copy_url_button.setEnabled(has_selection)
        self.delete_button.setEnabled(has_selection)
        self.zoom_in_button.setEnabled(has_selection)
        self.zoom_out_button.setEnabled(has_selection)
        self.reset_view_button.setEnabled(has_selection)
        if has_selection:
            service = self._selected_service()
            if service is not None:
                self._update_preview_metadata(service)
        else:
            self._reset_preview_panel()

    def _reset_preview_panel(self) -> None:
        self.preview_url_output.clear()
        self.zoom_label.setText("层级 -")
        self.map_preview.clear_service()

    def _update_preview_metadata(self, payload: dict[str, object], *, reset_view: bool = False) -> None:
        preview_url = str(payload.get("preview_url", "") or "")
        if preview_url:
            self.preview_url_output.setText(preview_url)
        else:
            self.preview_url_output.clear()
        self.map_preview.set_service(payload, reset_view=reset_view)

    def _update_zoom_label(self, zoom: int) -> None:
        self.zoom_label.setText(f"层级 Z{zoom}")

    def _update_preview_status(self, message: str) -> None:
        self.status_label.setText(message)

