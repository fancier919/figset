"""Map Excel chart JSON structures to matplotlib-friendly models."""

from __future__ import annotations

from typing import Any

from .app_state import chart_from_app_state
from .models import (
    AreaSettings,
    AxisSettings,
    BarPlacementMode,
    ChartTypeMode,
    ChartModel,
    CoordinateMode,
    ErrorBarSettings,
    RenderKind,
    SeriesData,
    SizeSettings,
    XValueMode,
)


class ExcelChartMapper:
    """Convert extracted Excel chart JSON into normalized chart models."""

    SCATTER_TYPES = {"xlXYScatter"}
    COLUMN_TYPES = {"xlColumnClustered", "xlColumnStacked", "xlColumnStacked100"}
    BAR_TYPES = {"xlBarClustered", "xlBarStacked", "xlBarStacked100"}

    def map(self, payload: dict[str, Any]) -> ChartModel:
        """Create a :class:`ChartModel` from raw Excel chart JSON."""

        if "Chart" in payload and "SchemaVersion" in payload:
            return chart_from_app_state(payload)
        chart_values = payload.get("ChartValues")
        if isinstance(chart_values, (dict, list)):
            return self._chart_from_chart_values(chart_values)
        if isinstance(payload.get("Serieses"), list):
            return self._chart_from_chart_values(payload)

        unified_type = str(payload.get("UnifiedChartType") or "")
        title = self._extract_title(payload.get("Title"))
        # A present null Legend means no legend; omitted legacy metadata keeps
        # the existing default. Normalize once for visibility and position.
        legend_value = payload.get("Legend", {})
        legend = legend_value if isinstance(legend_value, dict) else {}
        model = ChartModel(
            title=title,
            title_visible=bool(title),
            unified_chart_type=unified_type,
            chart_type=self.chart_type_to_chart_type(unified_type),
            bar_placement=self.chart_type_to_bar_placement(unified_type),
            x_mode=self.chart_type_to_x_mode(unified_type),
            coordinate_mode=self.chart_type_to_coordinate_mode(unified_type),
            x_axis=self._axis_settings(payload, "x_primary"),
            y_axis=self._axis_settings(payload, "y_primary"),
            x_secondary_axis=self._optional_axis_settings(payload, "x_secondary"),
            y_secondary_axis=self._optional_axis_settings(payload, "y_secondary"),
            legend_visible=self._truthy(
                legend.get("Visible", "msoTrue")
            ) if isinstance(legend_value, dict) else False,
            legend_position=self._legend_position(legend),
            sizes=self._size_settings(payload),
            chart_area=self._area_settings(
                payload.get("ChartArea", {}),
                fill_color="#f8fafc",
                border_visible=False,
            ),
            plot_area=self._area_settings(
                payload.get("PlotArea", {}),
                fill_color="#ffffff",
                border_visible=False,
            ),
            raw=payload,
        )

        serieses = payload.get("Serieses", {})
        if isinstance(serieses, dict):
            for index, (key, value) in enumerate(serieses.items(), start=1):
                if isinstance(value, dict):
                    series = self._series_from_dict(str(key), value)
                    series.legend_order = index
                    model.series.append(series)
        if model.coordinate_mode == "xy" and model.series:
            first_chart_type = model.series[0].chart_type
            model.chart_type = self.chart_type_to_chart_type(first_chart_type)
            model.x_mode = self.chart_type_to_x_mode(first_chart_type)
            model.coordinate_mode = self.coordinate_mode_for_chart(
                model.chart_type,
                model.x_mode,
            )
        if (
            model.y_secondary_axis is None
            and any(item.axis_group == "xlSecondary" for item in model.series)
        ):
            model.y_secondary_axis = AxisSettings()
        if model.bar_placement == "grouped":
            for item in model.series:
                if item.render_kind in {"column", "bar"}:
                    inferred = self.chart_type_to_bar_placement(item.chart_type)
                    if inferred != "grouped":
                        model.bar_placement = inferred
                        break

        return model

    def _chart_from_chart_values(self, payload: Any) -> ChartModel:
        """Create a basic chart from the canonical ChartValues payload."""

        chart_values = (
            {"Serieses": payload}
            if isinstance(payload, list)
            else payload if isinstance(payload, dict) else {}
        )
        chart_type = self._chart_values_chart_type(chart_values)
        x_mode = self._chart_values_x_mode(chart_values, chart_type)
        model = ChartModel(
            title="",
            title_visible=False,
            unified_chart_type="ChartValues",
            chart_type=chart_type,
            x_mode=x_mode,
            coordinate_mode=self.coordinate_mode_for_chart(chart_type, x_mode),
            legend_visible=True,
            raw={"ChartValues": chart_values},
        )

        serieses = chart_values.get("Serieses", [])
        if isinstance(serieses, list):
            for index, item in enumerate(serieses, start=1):
                if not isinstance(item, dict):
                    continue
                series = self._series_from_chart_values_item(index, item)
                series.legend_order = index
                model.series.append(series)

        return model

    def _chart_values_chart_type(self, chart_values: dict[str, Any]) -> ChartTypeMode:
        """Return chart-level type from ChartValues metadata."""

        value = str(
            chart_values.get("chart_type")
            or chart_values.get("ChartType")
            or chart_values.get("UnifiedChartType")
            or ""
        )
        if value in {"scatter", "line", "column", "bar"}:
            return value  # type: ignore[return-value]
        if value:
            return self.chart_type_to_chart_type(value)
        return "scatter"

    def _chart_values_x_mode(
        self,
        chart_values: dict[str, Any],
        chart_type: ChartTypeMode,
    ) -> XValueMode:
        """Return XValues interpretation from ChartValues metadata."""

        value = str(chart_values.get("x_mode") or chart_values.get("XMode") or "")
        if value in {"value", "category", "datetime"}:
            return value  # type: ignore[return-value]
        if chart_type in {"line", "column", "bar"}:
            return "category"
        return "value"

    def _series_from_chart_values_item(
        self,
        index: int,
        data: dict[str, Any],
    ) -> SeriesData:
        """Return a series from a ChartValues Serieses item."""

        name = str(data.get("Name") or f"Series {index}")
        chart_type = str(data.get("ChartType") or "xlXYScatterLines")
        y_values = self._number_list(data.get("Values"))
        x_values = self._list_or_range(data.get("XValues"), len(y_values))

        return SeriesData(
            key=f"series_{index}",
            name=name,
            chart_type=chart_type,
            render_kind=self.chart_type_to_render_kind(chart_type),
            x_values=x_values,
            y_values=y_values,
            marker_style="xlMarkerStyleCircle",
            marker_visible=True,
            line_width=2.0,
            plot_order=index,
            raw=data,
        )

    def _optional_axis_settings(
        self,
        payload: dict[str, Any],
        axis_key: str,
    ) -> AxisSettings | None:
        """Return optional secondary-axis settings when that axis exists."""

        axes = payload.get("Axes", {})
        if isinstance(axes, dict) and axis_key in axes:
            return self._axis_settings(payload, axis_key)
        return None

    @classmethod
    def chart_type_to_bar_placement(cls, chart_type: str) -> BarPlacementMode:
        """Infer bar stacking placement from an Excel chart type name."""

        if chart_type.endswith("Stacked100"):
            return "stacked100"
        if chart_type.endswith("Stacked"):
            return "stacked"
        return "grouped"

    @classmethod
    def chart_type_to_render_kind(cls, chart_type: str) -> RenderKind:
        """Map Excel chart type names to coarse matplotlib render kinds."""

        if chart_type in cls.COLUMN_TYPES:
            return "column"
        if chart_type in cls.BAR_TYPES:
            return "bar"
        if chart_type in cls.SCATTER_TYPES:
            return "scatter"
        return "line"

    @staticmethod
    def chart_type_to_chart_type(chart_type: str) -> ChartTypeMode:
        """Return the chart-level visual family for an Excel chart type."""

        if chart_type.startswith("xlBar"):
            return "bar"
        if chart_type.startswith("xlColumn"):
            return "column"
        if chart_type.startswith("xlLine"):
            return "line"
        if chart_type.startswith("xlXYScatter"):
            return "scatter"
        return "scatter"

    @staticmethod
    def chart_type_to_x_mode(chart_type: str) -> XValueMode:
        """Return whether XValues should be treated as values or labels."""

        if chart_type.startswith("xlXYScatter"):
            return "value"
        return "category"

    @staticmethod
    def coordinate_mode_for_chart(
        chart_type: ChartTypeMode,
        x_mode: XValueMode,
    ) -> CoordinateMode:
        """Return the legacy coordinate mode for chart type and X mode."""

        if chart_type == "bar" and x_mode == "category":
            return "category_y"
        if x_mode == "category":
            return "category_x"
        return "xy"

    @classmethod
    def chart_type_to_coordinate_mode(cls, chart_type: str) -> CoordinateMode:
        """Return the default coordinate interpretation for an Excel chart type."""

        return cls.coordinate_mode_for_chart(
            cls.chart_type_to_chart_type(chart_type),
            cls.chart_type_to_x_mode(chart_type),
        )

    def _series_from_dict(self, key: str, data: dict[str, Any]) -> SeriesData:
        chart_type = str(data.get("ChartType") or "")
        y_values = self._number_list(data.get("Values"))
        x_values = self._list_or_range(data.get("XValues"), len(y_values))
        line = data.get("Format", {}).get("Line", {})
        marker_size = self._optional_float(data.get("MarkerSize"))
        marker_style = self._optional_str(data.get("MarkerStyle"))
        marker_style = self._default_marker_style(chart_type, marker_style)
        line_color = self._rgb_to_hex(line.get("ForeColor", {}).get("RGB"))
        marker_fill_color = self._rgb_to_hex(data.get("MarkerBackgroundColor"))
        marker_line_color = self._rgb_to_hex(data.get("MarkerForegroundColor"))
        line_visible_value = line.get("Visible")
        data_labels = data.get("DataLabels", {})
        if not isinstance(data_labels, dict):
            data_labels = {}
        data_label_font = data_labels.get("Font", {})
        if not isinstance(data_label_font, dict):
            data_label_font = {}
        data_label_color = self._rgb_to_hex(data_label_font.get("Color"))
        error_bars = data.get("ErrorBars")
        if not isinstance(error_bars, dict):
            error_bars = {}

        return SeriesData(
            key=key,
            name=str(data.get("Name") or key),
            chart_type=chart_type,
            render_kind=self.chart_type_to_render_kind(chart_type),
            x_values=x_values,
            y_values=y_values,
            is_filtered=bool(data.get("IsFiltered", False)),
            axis_group=str(data.get("AxisGroup") or "xlPrimary"),
            marker_style=marker_style,
            marker_visible=self._default_marker_visible(chart_type, marker_style),
            marker_size=marker_size,
            marker_fill_color=marker_fill_color,
            marker_fill_json_color=marker_fill_color,
            marker_fill_manual_color=marker_fill_color,
            marker_fill_color_source="json" if marker_fill_color else "auto",
            marker_line_color=marker_line_color,
            marker_line_json_color=marker_line_color,
            marker_line_manual_color=marker_line_color,
            marker_line_color_source="json" if marker_line_color else "auto",
            color=line_color,
            json_color=line_color,
            manual_color=line_color,
            color_source="json" if line_color else "auto",
            line_visible=(
                chart_type not in self.SCATTER_TYPES
                if line_visible_value is None
                else self._truthy(line_visible_value)
            ),
            line_width=self._optional_float(line.get("Weight")) or 2.0,
            line_style=self._line_style(line.get("DashStyle")),
            plot_order=self._optional_int(data.get("PlotOrder")) or 1,
            data_labels_visible=self._data_labels_visible(data_labels),
            data_label_content=self._data_label_content(data_labels),
            data_label_position=self._data_label_position(
                data_labels.get("Position")
            ),
            data_label_color=data_label_color or "#334155",
            data_label_size=self._optional_float(data_label_font.get("Size")) or 9.0,
            y_error_bars=self._error_bar_settings(error_bars.get("Y")),
            x_error_bars=self._error_bar_settings(error_bars.get("X")),
            raw=data,
        )

    def _error_bar_settings(self, raw: Any) -> ErrorBarSettings:
        if not isinstance(raw, dict):
            return ErrorBarSettings()

        has_bounds = "Max" in raw or "Min" in raw
        has_delta = "Plus" in raw or "Minus" in raw
        has_value = "Value" in raw and raw.get("Value") is not None

        if "Visible" in raw:
            visible = self._truthy(raw.get("Visible"))
        else:
            visible = bool(has_bounds or has_delta or has_value)

        raw_mode = str(raw.get("Mode") or "").strip().lower()
        mode_map = {
            "fixed": "fixed",
            "fixedval": "fixed",
            "percent": "percent",
            "percentage": "percent",
            "delta": "delta",
            "custom": "delta",
            "cust": "delta",
            "bounds": "bounds",
            "minmax": "bounds",
            "range": "bounds",
        }
        mode = mode_map.get(raw_mode)
        if mode is None:
            if has_bounds:
                mode = "bounds"
            elif has_delta:
                mode = "delta"
            else:
                mode = "fixed"

        raw_include = str(raw.get("Include") or "both").strip().lower()
        if raw_include in {"plus", "xlerrorbarincludeplusvalues"}:
            include = "plus"
        elif raw_include in {"minus", "xlerrorbarincludeminusvalues"}:
            include = "minus"
        else:
            include = "both"

        fixed_value = max(0.0, self._optional_float(raw.get("Value")) or 0.0)
        if mode == "bounds":
            plus_values = self._number_list(raw.get("Max"))
            minus_values = self._number_list(raw.get("Min"))
        else:
            plus_values = self._number_list(raw.get("Plus"))
            minus_values = self._number_list(raw.get("Minus"))

        if "Cap" in raw:
            cap_visible = self._truthy(raw.get("Cap"))
        elif "EndStyle" in raw:
            cap_visible = str(raw.get("EndStyle") or "").strip().lower() not in {
                "xlnocap",
                "2",
                "false",
                "0",
                "none",
            }
        else:
            cap_visible = True

        cap_size = self._optional_float(raw.get("CapSize"))
        if cap_size is None:
            cap_size = 3.0

        fmt = raw.get("Format")
        line = fmt.get("Line") if isinstance(fmt, dict) else None
        if not isinstance(line, dict):
            line = {}
        fore_color = line.get("ForeColor")
        fore_rgb = fore_color.get("RGB") if isinstance(fore_color, dict) else None

        raw_color = raw.get("Color")
        if isinstance(raw_color, str) and raw_color.strip():
            color = raw_color.strip()
        else:
            color = self._rgb_to_hex(raw_color) or self._rgb_to_hex(fore_rgb) or ""

        line_width = (
            self._optional_float(raw.get("LineWidth"))
            or self._optional_float(line.get("Weight"))
            or 1.0
        )

        return ErrorBarSettings(
            visible=visible,
            mode=mode,  # type: ignore[arg-type]
            include=include,  # type: ignore[arg-type]
            fixed_value=fixed_value,
            plus_values=plus_values,
            minus_values=minus_values,
            color=color,
            line_width=line_width,
            cap_size=cap_size,
            cap_visible=cap_visible,
        )

    @staticmethod
    def _default_marker_style(
        chart_type: str,
        marker_style: str | None,
    ) -> str | None:
        """Return a usable marker style for marker-oriented chart types."""

        if marker_style:
            return marker_style
        if chart_type in {"xlLineMarkers", "xlXYScatter", "xlXYScatterLines"}:
            return "xlMarkerStyleCircle"
        return marker_style

    @staticmethod
    def _default_marker_visible(chart_type: str, marker_style: str | None) -> bool:
        """Return whether markers should be visible for an Excel chart type."""

        if marker_style == "xlMarkerStyleNone":
            return False
        if chart_type in {"xlXYScatterLinesNoMarkers", "xlXYScatterSmoothNoMarkers"}:
            return False
        return marker_style is not None or chart_type == "xlXYScatter"

    def _data_labels_visible(self, data_labels: dict[str, Any]) -> bool:
        """Return whether extracted data labels should be shown."""

        if "Visible" in data_labels:
            return self._truthy(data_labels.get("Visible"))
        return any(
            self._truthy(data_labels.get(key))
            for key in ("ShowValue", "ShowSeriesName", "ShowCategoryName")
        )

    def _data_label_content(self, data_labels: dict[str, Any]) -> str:
        """Map extracted label content flags to a compact internal value."""

        show_series = self._truthy(data_labels.get("ShowSeriesName"))
        show_x = self._truthy(data_labels.get("ShowCategoryName"))
        show_y = self._truthy(data_labels.get("ShowValue"))
        if show_series and show_y:
            return "series_y"
        if show_series:
            return "series"
        if show_x and show_y:
            return "xy"
        return "y"

    @staticmethod
    def _data_label_position(value: Any) -> str:
        """Map common Excel data-label positions to an internal value."""

        return {
            "xlLabelPositionAbove": "above",
            "xlLabelPositionRight": "right",
            "xlLabelPositionCenter": "center",
            "xlLabelPositionBelow": "below",
            "xlLabelPositionLeft": "left",
            0: "center",
            2: "above",
            3: "below",
            4: "left",
            5: "right",
        }.get(value, "above")

    def _size_settings(self, payload: dict[str, Any]) -> SizeSettings:
        chart_size = payload.get("ChartSize", {})
        chart_object = chart_size.get("ChartObject", {})
        plot_area = chart_size.get("PlotArea", {})

        chart_width = self._points_to_px(chart_object.get("Width"), 800)
        chart_height = self._points_to_px(chart_object.get("Height"), 480)
        plot_width = self._points_to_px(plot_area.get("Width"), chart_width - 140)
        plot_height = self._points_to_px(plot_area.get("Height"), chart_height - 140)

        return SizeSettings(
            chart_width_px=max(chart_width, 240),
            chart_height_px=max(chart_height, 180),
            plot_width_px=max(min(plot_width, chart_width), 160),
            plot_height_px=max(min(plot_height, chart_height), 120),
            export_width_px=max(chart_width, 240),
            export_height_px=max(chart_height, 180),
        )

    def _area_settings(
        self,
        payload: Any,
        fill_color: str,
        border_visible: bool,
    ) -> AreaSettings:
        """Map an Excel area payload to simple visual settings."""

        data = payload if isinstance(payload, dict) else {}
        line = data.get("Format", {}).get("Line", {})
        fill = data.get("Format", {}).get("Fill", {})
        border = data.get("Border", {})
        line_color = self._rgb_to_hex(line.get("ForeColor", {}).get("RGB"))
        fill_rgb = (
            fill.get("ForeColor", {}).get("RGB")
            if isinstance(fill, dict)
            else None
        )
        mapped_fill = self._rgb_to_hex(fill_rgb) or fill_color
        visible_value = line.get("Visible", border.get("LineStyle"))
        line_visible = (
            border_visible
            if visible_value is None
            else self._truthy(visible_value) or visible_value not in {
                -4142,
                "xlLineStyleNone",
                "msoFalse",
                False,
            }
        )
        return AreaSettings(
            fill_visible=True,
            fill_color=mapped_fill,
            fill_alpha=1.0,
            border_visible=line_visible,
            border_color=line_color or "#cbd5e1",
            border_style=self._line_style(line.get("DashStyle")),
            border_width=self._optional_float(line.get("Weight")) or 1.0,
        )

    def _axis_settings(
        self,
        payload: dict[str, Any],
        axis_key: str,
    ) -> AxisSettings:
        axes = payload.get("Axes", {})
        axis = axes.get(axis_key, {}) if isinstance(axes, dict) else {}
        axis_scale = payload.get("AxisScale", {})
        scale_types = axis_scale.get("ScaleType", {})
        scale_type = (
            scale_types.get(axis_key)
            if isinstance(scale_types, dict)
            else None
        )

        title = ""
        if self._truthy(axis.get("HasTitle")):
            title_payload = axis.get("AxisTitle", {})
            title = self._extract_title(title_payload)
        axis_visible = self._axis_visible(payload, axis_key)

        return AxisSettings(
            label=title,
            scale=self._scale_name(scale_type),
            major_grid=bool(axis.get("HasMajorGridlines", False)),
            minor_grid=bool(axis.get("HasMinorGridlines", False)),
            minimum=self._auto_number(axis, "MinimumScale", "MinimumScaleIsAuto"),
            maximum=self._auto_number(axis, "MaximumScale", "MaximumScaleIsAuto"),
            major_unit=self._auto_number(axis, "MajorUnit", "MajorUnitIsAuto"),
            minor_unit=self._auto_number(axis, "MinorUnit", "MinorUnitIsAuto"),
            crosses_at=self._optional_float(axis.get("CrossesAt")),
            display_unit=self._display_unit(axis.get("DisplayUnit")),
            major_tick_mark=self._tick_mark(axis.get("MajorTickMark")),
            minor_tick_mark=self._tick_mark(axis.get("MinorTickMark")),
            axis_line_visible=axis_visible,
            tick_marks_visible=axis_visible,
            tick_labels_visible=axis_visible,
            axis_label_visible=axis_visible,
            axis_line_color=self._rgb_to_hex(
                axis.get("Format", {}).get("Line", {}).get("ForeColor", {}).get("RGB")
            )
            or "#94a3b8",
            axis_line_style=self._line_style(
                axis.get("Format", {}).get("Line", {}).get("DashStyle")
            ),
            major_grid_color=self._rgb_to_hex(
                axis.get("MajorGridlines", {})
                .get("Format", {})
                .get("Line", {})
                .get("ForeColor", {})
                .get("RGB")
            )
            or "#d8dee8",
            minor_grid_color=self._rgb_to_hex(
                axis.get("MinorGridlines", {})
                .get("Format", {})
                .get("Line", {})
                .get("ForeColor", {})
                .get("RGB")
            )
            or "#edf1f7",
            major_grid_style=self._line_style(
                axis.get("MajorGridlines", {})
                .get("Format", {})
                .get("Line", {})
                .get("DashStyle")
            ),
            minor_grid_style=self._line_style(
                axis.get("MinorGridlines", {})
                .get("Format", {})
                .get("Line", {})
                .get("DashStyle")
            ),
        )

    @staticmethod
    def _extract_title(payload: Any) -> str:
        if isinstance(payload, dict):
            return str(payload.get("Text") or payload.get("Formula") or "")
        if payload is None:
            return ""
        return str(payload)

    @staticmethod
    def _legend_position(legend: dict[str, Any]) -> str:
        excel_position = str(legend.get("Position") or "")
        return {
            "xlLegendPositionBottom": "lower center",
            "xlLegendPositionTop": "upper center",
            "xlLegendPositionLeft": "center left",
            "xlLegendPositionRight": "center right",
            "xlLegendPositionCorner": "upper right",
        }.get(excel_position, "best")

    @staticmethod
    def _scale_name(value: Any) -> str:
        if str(value) == "xlScaleLogarithmic":
            return "log"
        return "linear"

    @classmethod
    def _axis_visible(cls, payload: dict[str, Any], axis_key: str) -> bool:
        """Return extracted axis visibility while preserving legacy defaults."""

        axis_scale = payload.get("AxisScale", {})
        visible_axes = axis_scale.get("Visible", {})
        if not isinstance(visible_axes, dict) or axis_key not in visible_axes:
            return True
        return cls._truthy(visible_axes.get(axis_key))

    @staticmethod
    def _display_unit(value: Any) -> str:
        return {
            "xlNone": "none",
            "xlHundreds": "hundreds",
            "xlThousands": "thousands",
            "xlTenThousands": "ten_thousands",
            "xlHundredThousands": "hundred_thousands",
            "xlMillions": "millions",
            "xlTenMillions": "ten_millions",
            "xlHundredMillions": "hundred_millions",
            "xlThousandMillions": "billions",
            "xlMillionMillions": "trillions",
        }.get(str(value), "none")

    @staticmethod
    def _tick_mark(value: Any) -> str:
        return {
            "xlTickMarkInside": "inside",
            "xlTickMarkOutside": "outside",
            "xlTickMarkCross": "cross",
            2: "inside",
            3: "outside",
            4: "cross",
        }.get(value, "outside")

    @staticmethod
    def _line_style(value: Any) -> str:
        return {
            "msoLineSolid": "solid",
            "msoLineDash": "dashed",
            "msoLineDashDot": "dashdot",
            "msoLineRoundDot": "dotted",
            "msoLineSquareDot": "dotted",
            1: "solid",
            4: "dashed",
            5: "dashdot",
            11: "dotted",
        }.get(value, "solid")

    @staticmethod
    def _truthy(value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if value is None:
            return False
        return str(value).lower() in {"true", "msotrue", "1", "yes"}

    @staticmethod
    def _optional_str(value: Any) -> str | None:
        if value is None:
            return None
        return str(value)

    @staticmethod
    def _optional_int(value: Any) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _optional_float(value: Any) -> float | None:
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @classmethod
    def _points_to_px(cls, value: Any, fallback: int) -> int:
        number = cls._optional_float(value)
        if number is None:
            return fallback
        return int(round(number * 96 / 72))

    def _auto_number(
        self,
        axis: dict[str, Any],
        value_key: str,
        auto_key: str,
    ) -> float | None:
        if bool(axis.get(auto_key, True)):
            return None
        return self._optional_float(axis.get(value_key))

    @staticmethod
    def _number_list(value: Any) -> list[float]:
        if not isinstance(value, list):
            return []
        numbers: list[float] = []
        for item in value:
            try:
                numbers.append(float(item))
            except (TypeError, ValueError):
                numbers.append(float("nan"))
        return numbers

    @staticmethod
    def _list_or_range(value: Any, fallback_length: int) -> list[Any]:
        if isinstance(value, list) and value:
            return value
        return list(range(1, fallback_length + 1))

    @staticmethod
    def _rgb_to_hex(value: Any) -> str | None:
        try:
            rgb = int(value)
        except (TypeError, ValueError):
            return None
        red = rgb & 0xFF
        green = (rgb >> 8) & 0xFF
        blue = (rgb >> 16) & 0xFF
        return f"#{red:02x}{green:02x}{blue:02x}"
