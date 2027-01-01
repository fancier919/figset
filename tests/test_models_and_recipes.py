"""Unit tests for power-10 formatting, app state serialization, and style recipes."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

try:
    from tests._test_helpers import ROOT, ensure_qapp
except ImportError:
    from _test_helpers import ROOT, ensure_qapp


from figset.app_state import (
    chart_from_app_state,
    chart_to_app_state,
)
from figset.models import (
    AxisSettings,
    ChartModel,
    SeriesData,
)
from figset.mpl_formatting import (
    axis_exponent_tag,
    format_power10_value,
    format_tick_label,
    parse_axis_exponent_tag,
)
from figset.style_recipes import (
    BUILTIN_STYLE_RECIPES,
    apply_global_font_settings,
    apply_recipe_to_chart,
    capture_recipe_from_chart,
    copy_plot_area_geometry,
    load_user_config,
    save_user_config,
)


class TestPower10Formatting(unittest.TestCase):
    def test_format_power10_value(self) -> None:
        self.assertEqual(format_power10_value(0.0, None), "0")
        self.assertEqual(format_power10_value(1000.0, None), r"$10^{3}$")
        self.assertEqual(format_power10_value(-100.0, None), r"$-10^{2}$")
        self.assertEqual(format_power10_value(2500.0, None), r"$2.5\times 10^{3}$")
        self.assertEqual(format_power10_value(0.001, None), r"$10^{-3}$")
        # Rounding rollover: 9.999 -> 1.0 * 10^1
        self.assertEqual(format_power10_value(9.999, 1), r"$1.0\times 10^{1}$")

    def test_format_tick_label_linear_power10_and_log_power(self) -> None:
        linear_axis = AxisSettings(number_format="power10")
        self.assertEqual(format_tick_label(1e4, 0, linear_axis, "linear"), r"$10^{4}$")

        log_axis = AxisSettings(scale="log", log_label_style="power")
        self.assertEqual(format_tick_label(1e-2, 0, log_axis, "log"), r"$10^{-2}$")

    def test_axis_exponent_tag_roundtrip(self) -> None:
        tag = axis_exponent_tag(3)
        self.assertEqual(tag, r"$\times 10^{3}$")
        self.assertEqual(parse_axis_exponent_tag("1e3", tag), 3)
        self.assertIsNone(parse_axis_exponent_tag("1e6", tag))
        self.assertEqual(axis_exponent_tag(0), "")


class TestAppStateAndRecipes(unittest.TestCase):
    def test_font_family_roundtrip_and_legacy_fallback(self) -> None:
        chart = ChartModel(font_family="BIZ UDGothic", title="Test")
        state = chart_to_app_state(chart)
        self.assertEqual(state["Chart"]["font_family"], "BIZ UDGothic")
        restored = chart_from_app_state(state)
        self.assertEqual(restored.font_family, "BIZ UDGothic")

        del state["Chart"]["font_family"]
        legacy = chart_from_app_state(state)
        self.assertEqual(legacy.font_family, "")

    def test_apply_recipe_preserves_data_ranges_and_labels(self) -> None:
        chart = ChartModel(
            title="実験結果 A",
            x_axis=AxisSettings(label="時間 [s]", minimum=10.0, maximum=90.0, major_unit=20.0),
            y_axis=AxisSettings(label="電流 [mA]", minimum=-5.0, maximum=55.0, major_unit=10.0),
            series=[
                SeriesData(
                    key="s1",
                    name="Sample 1",
                    chart_type="xlXYScatterLines",
                    render_kind="scatter",
                    x_values=[10.0, 50.0, 90.0],
                    y_values=[1.0, 25.0, 50.0],
                )
            ],
        )
        chart.sizes.chart_width_px = 900
        chart.sizes.plot_width_px = 700

        recipe = BUILTIN_STYLE_RECIPES[0]
        apply_recipe_to_chart(chart, recipe, include_plot_area=False)

        self.assertEqual(chart.title, "実験結果 A")
        self.assertEqual(chart.x_axis.label, "時間 [s]")
        self.assertEqual(chart.x_axis.minimum, 10.0)
        self.assertEqual(chart.x_axis.maximum, 90.0)
        self.assertEqual(chart.x_axis.major_unit, 20.0)
        self.assertEqual(chart.y_axis.minimum, -5.0)
        self.assertEqual(chart.y_axis.maximum, 55.0)
        self.assertEqual(chart.series[0].name, "Sample 1")
        self.assertEqual(chart.series[0].y_values, [1.0, 25.0, 50.0])
        self.assertEqual(chart.sizes.chart_width_px, 900)
        self.assertEqual(chart.sizes.plot_width_px, 700)
        # Style applied
        self.assertEqual(chart.font_family, recipe["font_family"])
        self.assertEqual(chart.y_axis.major_tick_mark, "inside")

        # Now apply with include_plot_area=True
        apply_recipe_to_chart(chart, recipe, include_plot_area=True)
        self.assertEqual(chart.sizes.plot_width_px, recipe["plot_area_geometry"]["plot_width_px"])

    def test_copy_plot_area_geometry_and_global_font(self) -> None:
        src = ChartModel()
        src.sizes.chart_width_px = 720
        src.sizes.chart_height_px = 420
        src.sizes.plot_width_px = 560
        src.sizes.plot_height_px = 300
        src.sizes.plot_left_px = 92
        src.sizes.plot_top_px = 46

        dst = ChartModel(y_secondary_axis=AxisSettings())
        copy_plot_area_geometry(src, dst)
        self.assertEqual(dst.sizes.chart_width_px, 720)
        self.assertEqual(dst.sizes.plot_width_px, 560)
        self.assertEqual(dst.sizes.plot_left_px, 92)
        self.assertEqual(dst.sizes.plot_top_px, 46)

        apply_global_font_settings(
            dst,
            font_family="Arial",
            axis_label_size=12.0,
            tick_label_size=10.5,
            legend_text_size=10.0,
        )
        self.assertEqual(dst.font_family, "Arial")
        self.assertEqual(dst.x_axis.axis_label_size, 12.0)
        self.assertEqual(dst.y_secondary_axis.tick_label_size, 10.5)
        self.assertEqual(dst.legend_text_size, 10.0)

    def test_user_config_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            chart = ChartModel(font_family="Arial")
            recipe = capture_recipe_from_chart(chart, "MyRecipe")
            ok = save_user_config(
                {"custom_recipes": [recipe], "locked_plot_area": None, "last_recipe_name": "MyRecipe"},
                cfg_path,
            )
            self.assertTrue(ok)
            loaded = load_user_config(cfg_path)
            self.assertEqual(len(loaded["custom_recipes"]), 1)
            self.assertEqual(loaded["custom_recipes"][0]["name"], "MyRecipe")
            self.assertIsInstance(loaded["favorite_fonts"], list)

    def test_math_fontset_and_annotation_font_roundtrip_and_legacy_fallback(self) -> None:
        from figset.models import AnnotationData

        chart = ChartModel(
            font_family="Arial",
            math_fontset="cm",
            annotations=[
                AnnotationData(key="a1", kind="text", text=r"$E = mc^2$", font_family="Consolas")
            ],
        )
        state = chart_to_app_state(chart)
        self.assertEqual(state["Chart"]["math_fontset"], "cm")
        self.assertEqual(state["Chart"]["annotations"][0]["font_family"], "Consolas")

        restored = chart_from_app_state(state)
        self.assertEqual(restored.math_fontset, "cm")
        self.assertEqual(restored.annotations[0].font_family, "Consolas")

        # Legacy JSON missing math_fontset and annotation font_family
        del state["Chart"]["math_fontset"]
        del state["Chart"]["annotations"][0]["font_family"]
        legacy = chart_from_app_state(state)
        self.assertEqual(legacy.math_fontset, "auto")
        self.assertEqual(legacy.annotations[0].font_family, "")

        # Recipe capture & apply preserves math_fontset
        recipe = capture_recipe_from_chart(chart, "MathRecipe")
        self.assertEqual(recipe["math_fontset"], "cm")
        dst = ChartModel()
        apply_recipe_to_chart(dst, recipe)
        self.assertEqual(dst.math_fontset, "cm")

    def test_validate_and_safe_mpl_text(self) -> None:
        from figset.mpl_formatting import safe_mpl_text, validate_mathtext

        self.assertIsNone(validate_mathtext("plain text"))
        self.assertEqual(safe_mpl_text("plain text"), "plain text")

        valid_math = r"電圧 $V_{\mathrm{rms}}$ ($\mathrm{mV}$)"
        self.assertIsNone(validate_mathtext(valid_math))
        self.assertEqual(safe_mpl_text(valid_math), valid_math)

        broken = r"broken $V_{"
        self.assertIsNotNone(validate_mathtext(broken))
        self.assertEqual(safe_mpl_text(broken), r"broken \$V_{")


if __name__ == "__main__":
    unittest.main()
