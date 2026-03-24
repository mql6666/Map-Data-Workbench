# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable

from PyQt5 import QtWidgets

from .desktop_api import DownloadPayload, normalize_base_url, save_download, suggested_vector_filename, upload_vector_and_download
from .desktop_shared import (
    VECTOR_OUTPUT_FORMATS,
    FileField,
    RequestContext,
    WorkerThread,
    build_action_strip,
    build_card_section,
    build_form_layout,
    build_hint_list,
    wrap_scroll_content,
)

if TYPE_CHECKING:
    from .desktop_window import DesktopWindow


class VectorTab(QtWidgets.QWidget):
    def __init__(self, window: "DesktopWindow", mode: str, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.window = window
        self.mode = mode
        self._worker: WorkerThread | None = None

        self.input_field = FileField()
        self.output_field = FileField()
        self.output_format = QtWidgets.QComboBox()
        self.output_format.addItems(VECTOR_OUTPUT_FORMATS)
        self.source_crs = QtWidgets.QLineEdit()
        self.target_crs = QtWidgets.QLineEdit()
        self.run_button = QtWidgets.QPushButton("开始转换")
        self.status_label = QtWidgets.QLabel("等待执行")

        self._build_ui()
        self._bind_events()

    def _build_ui(self) -> None:
        root_layout = wrap_scroll_content(self)

        split_layout = QtWidgets.QHBoxLayout()
        split_layout.setSpacing(16)

        left_column = QtWidgets.QVBoxLayout()
        left_column.setSpacing(16)

        io_card, io_layout = build_card_section("输入与输出", "先选源数据，再确认输出格式和目标文件位置。")
        io_form = build_form_layout()
        io_form.addRow("输入文件", self.input_field)
        io_form.addRow("输出格式", self.output_format)
        io_form.addRow("输出文件", self.output_field)
        io_layout.addLayout(io_form)
        left_column.addWidget(io_card)

        crs_title = "坐标参数"
        crs_desc = "格式转换时坐标系可选；坐标转换时必须同时填写源坐标系和目标坐标系。"
        crs_card, crs_layout = build_card_section(crs_title, crs_desc)
        crs_form = build_form_layout()
        crs_form.addRow("源坐标系", self.source_crs)
        crs_form.addRow("目标坐标系", self.target_crs)
        crs_layout.addLayout(crs_form)

        if self.mode == "transform":
            self.source_crs.setPlaceholderText("例如：EPSG:4326")
            self.target_crs.setPlaceholderText("例如：EPSG:3857")
        else:
            self.source_crs.setPlaceholderText("可选，例如：EPSG:4326")
            self.target_crs.setPlaceholderText("可选，需要重投影时填写")
        left_column.addWidget(crs_card)

        split_layout.addLayout(left_column, 7)

        guide_title = "转换说明" if self.mode == "convert" else "坐标转换说明"
        guide_desc = (
            "适合做格式变换，也可以附带完成一次重投影。"
            if self.mode == "convert"
            else "适合将现有矢量数据明确转换到新的坐标系。"
        )
        guide_card, guide_layout = build_card_section(guide_title, guide_desc)
        if self.mode == "convert":
            hints = [
                "支持 GeoJSON、JSON、KML、SHP(zip) 等常见矢量输入。",
                "输出为 SHP 时会自动保存成 zip 压缩包，避免单独丢失配套文件。",
                "如果源数据自带坐标系，可不填源坐标系；只有缺失时才需要手动指定。",
                "当目标坐标系留空时，只做格式转换，不做投影重算。",
            ]
        else:
            hints = [
                "坐标转换必须同时填写源坐标系和目标坐标系。",
                "输出格式可以和输入相同，也可以在转换坐标时顺带改成新的矢量格式。",
                "建议优先使用标准 EPSG 编码，便于后端稳定识别。",
                "如果结果要给其他 GIS 软件使用，优先考虑 GeoJSON 或 SHP。 ",
            ]
        guide_layout.addWidget(build_hint_list(hints))
        split_layout.addWidget(guide_card, 4)

        root_layout.addLayout(split_layout)
        root_layout.addWidget(_build_vector_examples(self.mode))
        root_layout.addWidget(build_action_strip(self.run_button, self.status_label, button_text="开始转换"))
        root_layout.addStretch()

    def _bind_events(self) -> None:
        self.input_field.button.clicked.connect(self._choose_input_file)
        self.output_field.button.clicked.connect(self._choose_output_file)
        self.output_format.currentTextChanged.connect(self._sync_output_suggestion)
        self.run_button.clicked.connect(self._submit)

    def _choose_input_file(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "选择输入文件",
            "",
            "矢量文件 (*.geojson *.json *.kml *.shp *.zip);;所有文件 (*.*)",
        )
        if path:
            self.input_field.setText(path)
            if not self.output_field.text():
                self._sync_output_suggestion()

    def _choose_output_file(self) -> None:
        suggested_name = self._suggested_filename()
        suffix = Path(suggested_name).suffix.lower()
        if suffix == ".zip":
            file_filter = "ZIP 压缩包 (*.zip);;所有文件 (*.*)"
        elif suffix == ".kml":
            file_filter = "KML 文件 (*.kml);;所有文件 (*.*)"
        else:
            file_filter = "GeoJSON 文件 (*.geojson *.json);;所有文件 (*.*)"
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "选择输出文件", suggested_name, file_filter)
        if path:
            self.output_field.setText(path)

    def _sync_output_suggestion(self) -> None:
        input_path = self.input_field.text()
        if not input_path:
            return
        self.output_field.setText(str(Path(input_path).with_name(self._suggested_filename())))

    def _suggested_filename(self) -> str:
        input_path = self.input_field.text() or "output.geojson"
        return suggested_vector_filename(input_path, self.output_format.currentText())

    def _submit(self) -> None:
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            input_path = self.input_field.text()
            if not input_path:
                raise ValueError("请选择输入文件。")

            output_path = self.output_field.text() or self._suggested_filename()
            normalized_output_path = self._normalize_output_path(output_path)
            source_crs = self.source_crs.text().strip()
            target_crs = self.target_crs.text().strip()
            if self.mode == "transform" and (not source_crs or not target_crs):
                raise ValueError("坐标转换必须填写源坐标系和目标坐标系。")

            form_data = {"output_format": self.output_format.currentText()}
            if source_crs:
                form_data["source_crs"] = source_crs
            if target_crs:
                form_data["target_crs"] = target_crs

            endpoint = "/api/v1/vector/transform" if self.mode == "transform" else "/api/v1/vector/convert"
            context = RequestContext(
                save_path=normalized_output_path,
                success_message=f"矢量转换结果已保存到：{normalized_output_path}",
            )
            self._run_request(
                task=lambda: (
                    context,
                    upload_vector_and_download(
                        base_url=base_url,
                        endpoint=endpoint,
                        upload_path=input_path,
                        form_data=form_data,
                        fallback_filename=self._suggested_filename(),
                    ),
                )
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _normalize_output_path(self, output_path: str) -> str:
        path = Path(output_path)
        output_format = self.output_format.currentText()
        if output_format == "shp" and path.suffix.lower() != ".zip":
            return str(path.with_suffix(".zip"))
        desired_suffix = ".json" if output_format == "json" else f".{output_format}"
        if output_format != "shp" and path.suffix.lower() != desired_suffix:
            return str(path.with_suffix(desired_suffix))
        return str(path)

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

    def _handle_error(self, message: str) -> None:
        self.status_label.setText("执行失败")
        self.window.show_error(message)

    def _handle_finished(self) -> None:
        self.setEnabled(True)
        self.run_button.setEnabled(True)
        self._worker = None


def _build_vector_examples(mode: str) -> QtWidgets.QFrame:
    title = "常见用法"
    subtitle = "把最常用的输入方式固定成短说明，减少来回试错。"
    frame, layout = build_card_section(title, subtitle)
    example_text = QtWidgets.QPlainTextEdit()
    example_text.setReadOnly(True)
    example_text.setMaximumHeight(140)
    if mode == "transform":
        example_text.setPlainText(
            "输入：source.geojson\n"
            "输出格式：geojson\n"
            "源坐标系：EPSG:4326\n"
            "目标坐标系：EPSG:3857\n\n"
            "适用场景：把经纬度数据转成 Web Mercator，方便和在线地图叠加。"
        )
    else:
        example_text.setPlainText(
            "输入：source.shp 或 source.zip\n"
            "输出格式：geojson / kml / shp\n"
            "源坐标系：留空或按需填写\n"
            "目标坐标系：留空或按需填写\n\n"
            "适用场景：做格式转换，必要时顺带做一次投影转换。"
        )
    layout.addWidget(example_text)
    return frame
