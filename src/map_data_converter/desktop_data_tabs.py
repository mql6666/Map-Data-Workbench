# -*- coding: utf-8 -*-
from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from PyQt5 import QtCore, QtGui, QtWidgets

from .desktop_api import (
    DownloadPayload,
    delete_json,
    download_from_endpoint,
    normalize_base_url,
    post_json_and_download,
    request_json,
    save_download,
    upload_dataset_and_get_json,
)
from .desktop_shared import (
    DATA_FORMATS,
    FileField,
    PreviewContext,
    RasterPreviewDialog,
    RequestContext,
    WorkerThread,
    build_card_section,
    build_form_layout,
    build_hint_list,
    build_raster_preview_pixmap,
    format_size as _format_size,
    wrap_scroll_content,
)

if TYPE_CHECKING:
    from .desktop_window import DesktopWindow


class DataManagementTab(QtWidgets.QWidget):
    def __init__(self, window: "DesktopWindow", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.window = window
        self.assets: list[dict[str, object]] = []
        self._worker: WorkerThread | None = None
        self._success_handler: Callable[[object], None] | None = None

        self.import_field = FileField()
        self.import_button = QtWidgets.QPushButton("导入数据")
        self.query_input = QtWidgets.QLineEdit()
        self.asset_type = QtWidgets.QComboBox()
        self.asset_type.addItem("全部", "")
        self.asset_type.addItem("矢量", "vector")
        self.asset_type.addItem("栅格", "raster")
        self.data_format = QtWidgets.QComboBox()
        self.data_format.addItem("全部", "")
        for item in DATA_FORMATS:
            self.data_format.addItem(item, item)
        self.search_button = QtWidgets.QPushButton("查询")
        self.refresh_button = QtWidgets.QPushButton("刷新")
        self.metadata_button = QtWidgets.QPushButton("查看元数据")
        self.preview_button = QtWidgets.QPushButton("查看数据")
        self.export_button = QtWidgets.QPushButton("导出数据")
        self.batch_export_button = QtWidgets.QPushButton("批量导出")
        self.delete_button = QtWidgets.QPushButton("删除所选")
        self.status_label = QtWidgets.QLabel("等待执行")
        self.table = QtWidgets.QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["资产ID", "名称", "类型", "格式", "导入时间", "大小"])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.detail_output = QtWidgets.QPlainTextEdit()
        self.detail_output.setReadOnly(True)

        self._build_ui()
        self._bind_events()
        self._sync_action_state()

    def _build_ui(self) -> None:
        root_layout = wrap_scroll_content(self)

        top_split = QtWidgets.QHBoxLayout()
        top_split.setSpacing(16)

        left_column = QtWidgets.QVBoxLayout()
        left_column.setSpacing(16)

        import_card, import_layout = build_card_section("导入资产", "支持直接导入矢量、栅格和成套 SHP 数据。")
        import_form = build_form_layout()
        import_form.addRow("导入文件", self.import_field)
        import_layout.addLayout(import_form)
        import_action_row = QtWidgets.QHBoxLayout()
        import_action_row.addWidget(self.import_button)
        import_action_row.addStretch()
        import_layout.addLayout(import_action_row)
        left_column.addWidget(import_card)

        filter_card, filter_layout = build_card_section("筛选与查询", "通过关键字、类型和格式快速定位已经导入的数据。")
        filter_grid = QtWidgets.QGridLayout()
        filter_grid.setHorizontalSpacing(12)
        filter_grid.setVerticalSpacing(12)
        filter_grid.addWidget(QtWidgets.QLabel("关键字"), 0, 0)
        filter_grid.addWidget(self.query_input, 0, 1, 1, 3)
        filter_grid.addWidget(QtWidgets.QLabel("类型"), 1, 0)
        filter_grid.addWidget(self.asset_type, 1, 1)
        filter_grid.addWidget(QtWidgets.QLabel("格式"), 1, 2)
        filter_grid.addWidget(self.data_format, 1, 3)
        filter_layout.addLayout(filter_grid)
        filter_action_row = QtWidgets.QHBoxLayout()
        filter_action_row.addWidget(self.search_button)
        filter_action_row.addWidget(self.refresh_button)
        filter_action_row.addStretch()
        filter_layout.addLayout(filter_action_row)
        left_column.addWidget(filter_card)

        top_split.addLayout(left_column, 7)

        right_card, right_layout = build_card_section("使用说明", "把导入、筛选、预览和导出固定成稳定流程，避免在一页里来回找按钮。")
        right_layout.addWidget(
            build_hint_list(
                [
                    "导入后数据会复制到本地数据仓库，后续查询和导出都基于仓库执行。",
                    "查看元数据适合确认坐标系、要素数量和栅格摘要，不会触发真正下载。",
                    "查看数据会优先展示结构化预览；栅格数据会在客户端内弹出预览窗口。",
                    "批量导出会打包为一个 ZIP，适合一次性交付多条资产。",
                ]
            )
        )
        top_split.addWidget(right_card, 4)

        result_card, result_layout = build_card_section("资产列表", "先选中一条或多条资产，再执行查看、导出或删除。")
        primary_actions = QtWidgets.QHBoxLayout()
        primary_actions.setSpacing(10)
        primary_actions.addWidget(self.metadata_button)
        primary_actions.addWidget(self.preview_button)
        primary_actions.addWidget(self.export_button)
        primary_actions.addStretch()

        secondary_actions = QtWidgets.QHBoxLayout()
        secondary_actions.setSpacing(10)
        secondary_actions.addWidget(self.batch_export_button)
        secondary_actions.addWidget(self.delete_button)
        secondary_actions.addStretch()

        self.table.setMinimumHeight(300)
        result_layout.addLayout(primary_actions)
        result_layout.addLayout(secondary_actions)
        result_layout.addWidget(self.table)

        detail_card, detail_layout = build_card_section("数据详情", "显示元数据、查询结果和预览返回的结构化内容。")
        self.detail_output.setMinimumHeight(220)
        detail_layout.addWidget(self.detail_output)

        status_card, status_layout = build_card_section("执行状态", "这里会反馈当前查询、导入和导出的处理状态。")
        self.status_label.setObjectName("HintText")
        status_layout.addWidget(self.status_label, alignment=QtCore.Qt.AlignLeft)

        root_layout.addLayout(top_split)
        root_layout.addWidget(result_card)
        root_layout.addWidget(detail_card)
        root_layout.addWidget(status_card)
        root_layout.addStretch()

    def _bind_events(self) -> None:
        self.import_field.button.clicked.connect(self._choose_import_file)
        self.import_button.clicked.connect(self._import_dataset)
        self.search_button.clicked.connect(self.refresh_assets)
        self.refresh_button.clicked.connect(self.refresh_assets)
        self.metadata_button.clicked.connect(self._view_metadata)
        self.preview_button.clicked.connect(self._view_preview)
        self.export_button.clicked.connect(self._export_asset)
        self.batch_export_button.clicked.connect(self._batch_export_assets)
        self.delete_button.clicked.connect(self._delete_assets)
        self.table.itemSelectionChanged.connect(self._sync_action_state)

    def _choose_import_file(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "选择数据文件",
            "",
            "数据文件 (*.geojson *.json *.kml *.shp *.zip *.tif *.tiff *.img);;所有文件 (*.*)",
        )
        if path:
            self.import_field.setText(path)

    def _import_dataset(self) -> None:
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            input_path = self.import_field.text()
            if not input_path:
                raise ValueError("请选择要导入的数据文件。")
            self._run_task(
                task=lambda: upload_dataset_and_get_json(
                    base_url=base_url,
                    endpoint="/api/v1/data/import",
                    upload_path=input_path,
                    form_data={},
                ),
                success_handler=self._handle_import_success,
                busy_text="正在导入数据...",
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def refresh_assets(self) -> None:
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            params: dict[str, str] = {}
            if self.query_input.text().strip():
                params["q"] = self.query_input.text().strip()
            if self.asset_type.currentData():
                params["asset_type"] = str(self.asset_type.currentData())
            if self.data_format.currentData():
                params["data_format"] = str(self.data_format.currentData())
            self._run_task(
                task=lambda: request_json(
                    base_url=base_url,
                    endpoint="/api/v1/data/assets",
                    params=params,
                ),
                success_handler=self._handle_assets_success,
                busy_text="正在查询数据...",
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _view_metadata(self) -> None:
        asset = self._selected_asset()
        if asset is None:
            self.window.show_error("请先选择一条数据。")
            return
        self._run_detail_request(asset_id=str(asset["asset_id"]), endpoint="metadata", busy_text="正在读取元数据...")

    def _view_preview(self) -> None:
        asset = self._selected_asset()
        if asset is None:
            self.window.show_error("请先选择一条数据。")
            return
        asset_id = str(asset["asset_id"])
        if str(asset.get("asset_type")) == "raster":
            try:
                base_url = normalize_base_url(self.window.base_url_input.text())
                context = PreviewContext(
                    asset_type="raster",
                    asset_id=asset_id,
                    asset_name=str(asset.get("name", asset_id)),
                )
                self._run_task(
                    task=lambda: (
                        context,
                        request_json(
                            base_url=base_url,
                            endpoint=f"/api/v1/data/assets/{asset_id}/preview",
                            params=None,
                        ),
                        download_from_endpoint(
                            base_url=base_url,
                            endpoint=f"/api/v1/data/assets/{asset_id}/download",
                            params=None,
                            fallback_filename=str(asset.get("export_filename") or asset.get("original_filename") or "raster.bin"),
                        ),
                    ),
                    success_handler=self._handle_raster_preview_success,
                    busy_text="正在读取栅格预览...",
                )
            except Exception as exc:  # noqa: BLE001
                self.window.show_error(str(exc))
            return

        self._run_detail_request(asset_id=asset_id, endpoint="preview", busy_text="正在读取数据详情...")

    def _export_asset(self) -> None:
        asset = self._selected_asset()
        if asset is None:
            self.window.show_error("请先选择一条数据。")
            return
        suggested_name = str(asset.get("export_filename") or asset.get("original_filename") or "dataset.bin")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "选择导出文件", suggested_name, "所有文件 (*.*)")
        if not path:
            return
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            context = RequestContext(
                save_path=path,
                success_message=f"数据已导出到：{path}",
            )
            self._run_task(
                task=lambda: (
                    context,
                    download_from_endpoint(
                        base_url=base_url,
                        endpoint=f"/api/v1/data/assets/{asset['asset_id']}/download",
                        params=None,
                        fallback_filename=suggested_name,
                    ),
                ),
                success_handler=self._handle_export_success,
                busy_text="正在导出数据...",
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _batch_export_assets(self) -> None:
        assets = self._selected_assets()
        if not assets:
            self.window.show_error("请先选择至少一条数据。")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "选择批量导出文件",
            "managed-assets-export.zip",
            "ZIP 压缩包 (*.zip);;所有文件 (*.*)",
        )
        if not path:
            return
        if Path(path).suffix.lower() != ".zip":
            path = str(Path(path).with_suffix(".zip"))

        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            context = RequestContext(
                save_path=path,
                success_message=f"批量导出结果已保存到：{path}",
            )
            asset_ids = [str(asset["asset_id"]) for asset in assets]
            self._run_task(
                task=lambda: (
                    context,
                    post_json_and_download(
                        base_url=base_url,
                        endpoint="/api/v1/data/assets/export-batch",
                        payload={"asset_ids": asset_ids},
                        fallback_filename="managed-assets-export.zip",
                    ),
                ),
                success_handler=self._handle_batch_export_success,
                busy_text="正在批量导出数据...",
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _delete_assets(self) -> None:
        assets = self._selected_assets()
        if not assets:
            self.window.show_error("请先选择至少一条数据。")
            return

        names = "、".join(str(asset.get("name", asset.get("asset_id", ""))) for asset in assets[:5])
        if len(assets) > 5:
            names = f"{names} 等 {len(assets)} 条"
        answer = QtWidgets.QMessageBox.question(
            self,
            "确认删除",
            f"确定删除以下数据吗？\n{names}",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if answer != QtWidgets.QMessageBox.Yes:
            return

        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            asset_ids = [str(asset["asset_id"]) for asset in assets]
            self._run_task(
                task=lambda: [
                    delete_json(base_url=base_url, endpoint=f"/api/v1/data/assets/{asset_id}")
                    for asset_id in asset_ids
                ],
                success_handler=self._handle_delete_success,
                busy_text="正在删除数据...",
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _run_detail_request(self, *, asset_id: str, endpoint: str, busy_text: str) -> None:
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            self._run_task(
                task=lambda: request_json(
                    base_url=base_url,
                    endpoint=f"/api/v1/data/assets/{asset_id}/{endpoint}",
                    params=None,
                ),
                success_handler=self._handle_detail_success,
                busy_text=busy_text,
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

    def _handle_import_success(self, payload: object) -> None:
        assert isinstance(payload, dict)
        self.assets = [payload, *self.assets]
        self._populate_table()
        self.detail_output.setPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        self.status_label.setText("导入完成")
        self.window.append_log(f"已导入数据：{payload.get('name', payload.get('asset_id', '未知'))}")

    def _handle_assets_success(self, payload: object) -> None:
        assert isinstance(payload, dict)
        items = payload.get("items", [])
        self.assets = items if isinstance(items, list) else []
        self._populate_table()
        self.detail_output.setPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        self.status_label.setText(f"查询完成，共 {payload.get('total', len(self.assets))} 条")

    def _handle_detail_success(self, payload: object) -> None:
        assert isinstance(payload, dict)
        self.detail_output.setPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        self.status_label.setText("读取完成")

    def _handle_raster_preview_success(self, payload: object) -> None:
        context, preview_payload, download_payload = payload
        assert isinstance(context, PreviewContext)
        assert isinstance(preview_payload, dict)
        assert isinstance(download_payload, DownloadPayload)

        self.detail_output.setPlainText(json.dumps(preview_payload, ensure_ascii=False, indent=2))
        pixmap = self._build_raster_preview_pixmap(download_payload.content)
        dialog = RasterPreviewDialog(
            title=f"栅格预览 - {context.asset_name}",
            pixmap=pixmap,
            metadata_text=json.dumps(preview_payload, ensure_ascii=False, indent=2),
            parent=self.window,
        )
        self.status_label.setText("读取完成")
        dialog.exec_()

    def _handle_export_success(self, payload: object) -> None:
        context, download_payload = payload
        assert isinstance(context, RequestContext)
        assert isinstance(download_payload, DownloadPayload)
        final_path = save_download(download_payload, context.save_path)
        self.status_label.setText(f"导出完成：{final_path}")
        self.window.append_log(context.success_message.replace(context.save_path, str(final_path)))

    def _handle_batch_export_success(self, payload: object) -> None:
        self._handle_export_success(payload)

    def _handle_delete_success(self, payload: object) -> None:
        assert isinstance(payload, list)
        deleted_ids = {str(item.get("asset_id")) for item in payload if isinstance(item, dict)}
        self.assets = [asset for asset in self.assets if str(asset.get("asset_id")) not in deleted_ids]
        self._populate_table()
        self.detail_output.setPlainText(
            json.dumps({"deleted_count": len(deleted_ids), "asset_ids": sorted(deleted_ids)}, ensure_ascii=False, indent=2)
        )
        self.status_label.setText(f"删除完成，共 {len(deleted_ids)} 条")
        self.window.append_log(f"已删除数据资产 {len(deleted_ids)} 条。")

    def _populate_table(self) -> None:
        self.table.setRowCount(len(self.assets))
        for row_index, asset in enumerate(self.assets):
            values = [
                str(asset.get("asset_id", "")),
                str(asset.get("name", "")),
                "矢量" if asset.get("asset_type") == "vector" else "栅格",
                str(asset.get("format", "")),
                str(asset.get("imported_at", "")),
                _format_size(int(asset.get("size_bytes", 0))),
            ]
            for column, value in enumerate(values):
                self.table.setItem(row_index, column, QtWidgets.QTableWidgetItem(value))
        self.table.resizeColumnsToContents()
        self._sync_action_state()

    def _selected_asset(self) -> dict[str, object] | None:
        selected_assets = self._selected_assets()
        if len(selected_assets) != 1:
            return None
        return selected_assets[0]

    def _selected_assets(self) -> list[dict[str, object]]:
        selection_model = self.table.selectionModel()
        if selection_model is None:
            return []
        rows = sorted({index.row() for index in selection_model.selectedRows()})
        return [self.assets[row] for row in rows if 0 <= row < len(self.assets)]

    def _build_raster_preview_pixmap(self, content: bytes) -> QtGui.QPixmap:
        return build_raster_preview_pixmap(content)

    def _sync_action_state(self) -> None:
        selected_assets = self._selected_assets()
        has_single_selection = len(selected_assets) == 1
        has_selection = len(selected_assets) >= 1
        self.metadata_button.setEnabled(has_single_selection)
        self.preview_button.setEnabled(has_single_selection)
        self.export_button.setEnabled(has_single_selection)
        self.batch_export_button.setEnabled(has_selection)
        self.delete_button.setEnabled(has_selection)

class LogManagementTab(QtWidgets.QWidget):
    def __init__(self, window: "DesktopWindow", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.window = window
        self.logs: list[dict[str, object]] = []
        self._worker: WorkerThread | None = None
        self._success_handler: Callable[[object], None] | None = None

        self.refresh_button = QtWidgets.QPushButton("刷新日志")
        self.view_button = QtWidgets.QPushButton("查看内容")
        self.download_button = QtWidgets.QPushButton("下载日志")
        self.delete_button = QtWidgets.QPushButton("删除日志")
        self.line_count = QtWidgets.QSpinBox()
        self.line_count.setRange(50, 5000)
        self.line_count.setValue(300)
        self.status_label = QtWidgets.QLabel("等待执行")
        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["日志路径", "组件", "大小", "更新时间"])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.detail_output = QtWidgets.QPlainTextEdit()
        self.detail_output.setReadOnly(True)

        self._build_ui()
        self._bind_events()
        self._sync_action_state()

    def _build_ui(self) -> None:
        root_layout = wrap_scroll_content(self)

        top_split = QtWidgets.QHBoxLayout()
        top_split.setSpacing(16)

        left_card, left_layout = build_card_section("日志列表", "先刷新日志列表，再选择需要查看、下载或删除的目标文件。")
        controls = QtWidgets.QHBoxLayout()
        controls.setSpacing(10)
        controls.addWidget(self.refresh_button)
        controls.addWidget(self.view_button)
        controls.addWidget(self.download_button)
        controls.addWidget(self.delete_button)
        controls.addStretch()

        options_row = QtWidgets.QHBoxLayout()
        options_row.setSpacing(10)
        options_row.addWidget(QtWidgets.QLabel("查看行数"))
        options_row.addWidget(self.line_count)
        options_row.addStretch()

        self.table.setMinimumHeight(280)
        left_layout.addLayout(controls)
        left_layout.addLayout(options_row)
        left_layout.addWidget(self.table)
        top_split.addWidget(left_card, 7)

        right_card, right_layout = build_card_section("日志说明", "用来快速定位服务端和桌面端的运行问题。")
        right_layout.addWidget(
            build_hint_list(
                [
                    "刷新日志会重新读取当前日志目录下的文件清单。",
                    "查看内容会按行数限制读取尾部内容，适合快速看最近报错。",
                    "下载日志会保留原始文件名，便于提交给其他人排查。",
                    "删除日志是物理删除，请确认后再执行。",
                ]
            )
        )
        top_split.addWidget(right_card, 4)

        detail_card, detail_layout = build_card_section("日志内容", "这里显示当前选中日志文件的文本内容或接口返回结果。")
        self.detail_output.setMinimumHeight(260)
        detail_layout.addWidget(self.detail_output)

        status_card, status_layout = build_card_section("执行状态", "这里展示日志查询、下载和删除的当前状态。")
        self.status_label.setObjectName("HintText")
        status_layout.addWidget(self.status_label, alignment=QtCore.Qt.AlignLeft)

        root_layout.addLayout(top_split)
        root_layout.addWidget(detail_card)
        root_layout.addWidget(status_card)
        root_layout.addStretch()

    def _bind_events(self) -> None:
        self.refresh_button.clicked.connect(self.refresh_logs)
        self.view_button.clicked.connect(self._view_log)
        self.download_button.clicked.connect(self._download_log)
        self.delete_button.clicked.connect(self._delete_log)
        self.table.itemSelectionChanged.connect(self._sync_action_state)

    def refresh_logs(self) -> None:
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            self._run_task(
                task=lambda: request_json(base_url=base_url, endpoint="/api/v1/logs", params=None),
                success_handler=self._handle_logs_success,
                busy_text="正在读取日志列表...",
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _view_log(self) -> None:
        selected = self._selected_log()
        if selected is None:
            self.window.show_error("请先选择一条日志文件。")
            return
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            self._run_task(
                task=lambda: request_json(
                    base_url=base_url,
                    endpoint="/api/v1/logs/content",
                    params={"path": str(selected["path"]), "lines": str(self.line_count.value())},
                ),
                success_handler=self._handle_content_success,
                busy_text="正在读取日志内容...",
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _download_log(self) -> None:
        selected = self._selected_log()
        if selected is None:
            self.window.show_error("请先选择一条日志文件。")
            return
        suggested_name = Path(str(selected["path"])).name
        save_path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "选择日志保存位置", suggested_name, "日志文件 (*.*)")
        if not save_path:
            return
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            context = RequestContext(
                save_path=save_path,
                success_message=f"日志文件已保存到：{save_path}",
            )
            self._run_task(
                task=lambda: (
                    context,
                    download_from_endpoint(
                        base_url=base_url,
                        endpoint="/api/v1/logs/download",
                        params={"path": str(selected["path"])},
                        fallback_filename=suggested_name,
                    ),
                ),
                success_handler=self._handle_download_success,
                busy_text="正在下载日志文件...",
            )
        except Exception as exc:  # noqa: BLE001
            self.window.show_error(str(exc))

    def _delete_log(self) -> None:
        selected = self._selected_log()
        if selected is None:
            self.window.show_error("请先选择一条日志文件。")
            return
        answer = QtWidgets.QMessageBox.question(
            self,
            "确认删除",
            f"确定删除日志文件“{selected['path']}”吗？",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if answer != QtWidgets.QMessageBox.Yes:
            return
        try:
            base_url = normalize_base_url(self.window.base_url_input.text())
            self._run_task(
                task=lambda: delete_json(
                    base_url=base_url,
                    endpoint="/api/v1/logs",
                    params={"path": str(selected["path"])},
                ),
                success_handler=self._handle_delete_success,
                busy_text="正在删除日志文件...",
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

    def _handle_logs_success(self, payload: object) -> None:
        assert isinstance(payload, dict)
        items = payload.get("items", [])
        self.logs = items if isinstance(items, list) else []
        self._populate_table()
        self.detail_output.setPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        self.status_label.setText(f"读取完成，共 {payload.get('total', len(self.logs))} 条")

    def _handle_content_success(self, payload: object) -> None:
        assert isinstance(payload, dict)
        content = str(payload.get("content", ""))
        self.detail_output.setPlainText(content)
        self.status_label.setText("读取完成")

    def _handle_download_success(self, payload: object) -> None:
        context, download_payload = payload
        assert isinstance(context, RequestContext)
        assert isinstance(download_payload, DownloadPayload)
        final_path = save_download(download_payload, context.save_path)
        self.status_label.setText(f"下载完成：{final_path}")
        self.window.append_log(context.success_message.replace(context.save_path, str(final_path)))

    def _handle_delete_success(self, payload: object) -> None:
        assert isinstance(payload, dict)
        deleted_path = str(payload.get("path", ""))
        self.logs = [item for item in self.logs if str(item.get("path")) != deleted_path]
        self._populate_table()
        self.detail_output.setPlainText(json.dumps(payload, ensure_ascii=False, indent=2))
        self.status_label.setText("删除完成")
        self.window.append_log(f"已删除日志文件：{deleted_path}")

    def _populate_table(self) -> None:
        self.table.setRowCount(len(self.logs))
        for row_index, item in enumerate(self.logs):
            values = [
                str(item.get("path", "")),
                str(item.get("component", "")),
                _format_size(int(item.get("size_bytes", 0))),
                str(item.get("modified_at", "")),
            ]
            for column, value in enumerate(values):
                self.table.setItem(row_index, column, QtWidgets.QTableWidgetItem(value))
        self.table.resizeColumnsToContents()
        self._sync_action_state()

    def _selected_log(self) -> dict[str, object] | None:
        selection_model = self.table.selectionModel()
        if selection_model is None:
            return None
        selected_rows = selection_model.selectedRows()
        if len(selected_rows) != 1:
            return None
        row = selected_rows[0].row()
        if not (0 <= row < len(self.logs)):
            return None
        return self.logs[row]

    def _sync_action_state(self) -> None:
        has_selection = self._selected_log() is not None
        self.view_button.setEnabled(has_selection)
        self.download_button.setEnabled(has_selection)
        self.delete_button.setEnabled(has_selection)

