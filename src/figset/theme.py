"""Modern studio stylesheet for figset."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QIcon


def load_app_icon() -> QIcon:
    """Load the multi-resolution figset icon (ICO preferred, SVG fallback)."""

    assets_dir = Path(__file__).resolve().parent / "assets"
    ico_path = assets_dir / "app_icon.ico"
    if ico_path.exists():
        icon = QIcon(str(ico_path))
        if not icon.isNull():
            return icon
    svg_path = assets_dir / "app_icon.svg"
    if svg_path.exists():
        return QIcon(str(svg_path))
    return QIcon()


def studio_stylesheet(font_stack: str) -> str:
    """Return the application-wide Qt stylesheet."""

    chevron_path = (
        Path(__file__).resolve().parent / "assets" / "chevron_down.svg"
    ).as_posix()
    chevron_up_path = (
        Path(__file__).resolve().parent / "assets" / "chevron_up.svg"
    ).as_posix()
    check_path = (
        Path(__file__).resolve().parent / "assets" / "check.svg"
    ).as_posix()
    sheet = """
    QMainWindow, QDialog, QWidget#studioRoot {
        background: #F6F8FB;
        color: #0F172A;
        font-size: 12px;
    }
    QWidget {
        font-family: __FONT_STACK__;
        font-size: 12px;
    }

    /* Top Command Bar */
    QFrame#commandBar {
        background: #FFFFFF;
        border-bottom: 1px solid #E2E8F0;
    }
    QFrame#tabStripBar {
        background: #F8FAFC;
        border-bottom: 1px solid #E2E8F0;
    }
    QFrame#artboardStage {
        background: #ECEFF4;
    }
    QScrollArea#artboardScroll {
        background: #ECEFF4;
        border: 0;
    }
    QScrollArea#artboardScroll > QWidget > QWidget {
        background: #ECEFF4;
    }
    QFrame#bottomMicroBar {
        background: #FFFFFF;
        border-top: 1px solid #E2E8F0;
        border-bottom: 1px solid #CBD5E1;
    }
    QFrame#inspectorContainer {
        background: #F6F8FB;
        border-left: 1px solid #E2E8F0;
    }
    QFrame#inspectorHeaderBar {
        background: #FFFFFF;
        border-bottom: 1px solid #E2E8F0;
    }
    QFrame#inspectorFooterBar {
        background: #FFFFFF;
        border-top: 1px solid #E2E8F0;
    }
    QScrollArea#inspectorScroll {
        background: transparent;
        border: 0;
    }
    QScrollArea#inspectorScroll > QWidget > QWidget {
        background: transparent;
    }

    /* Welcome Drop Card */
    QFrame#welcomeCard {
        background: #FFFFFF;
        border: 2px dashed #CBD5E1;
        border-radius: 14px;
    }
    QFrame#welcomeCard[dragActive="true"] {
        border-color: #2563EB;
        background: #EFF6FF;
    }
    QLabel#welcomeTitle {
        font-size: 17px;
        font-weight: 700;
        color: #0F172A;
    }
    QLabel#welcomeSub {
        font-size: 12px;
        color: #64748B;
    }

    /* Section Cards */
    QFrame#sectionCard {
        background: #FFFFFF;
        border: 1px solid #E2E8F0;
        border-radius: 9px;
    }
    QLabel#sectionTitle {
        color: #334155;
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 0.3px;
    }
    QPushButton#sectionCollapseButton {
        background: transparent;
        border: 0;
        color: #334155;
        font-size: 11px;
        font-weight: 700;
        text-align: left;
        padding: 2px 0;
    }
    QPushButton#sectionCollapseButton:hover {
        color: #2563EB;
    }
    QLabel#fieldLabel {
        color: #475569;
        font-size: 12px;
    }
    QLabel#scrubLabel {
        color: #475569;
        font-size: 12px;
    }
    QLabel#scrubLabel[muted="true"] {
        color: #64748B;
        font-size: 11px;
    }
    QLabel#scrubLabel:hover, QLabel#scrubLabel[muted="true"]:hover {
        color: #2563EB;
    }
    QLabel#mutedHint {
        color: #64748B;
        font-size: 11px;
    }
    QLabel#microInfo {
        color: #475569;
        font-size: 11px;
    }
    QLabel#selectionPill {
        background: #EFF6FF;
        color: #1D4ED8;
        border: 1px solid #BFDBFE;
        border-radius: 10px;
        padding: 2px 9px;
        font-size: 11px;
        font-weight: 600;
    }

    /* Buttons */
    QPushButton {
        background: #F1F5F9;
        border: 1px solid #E2E8F0;
        border-radius: 6px;
        color: #0F172A;
        padding: 4px 10px;
        font-size: 12px;
        font-weight: 500;
    }
    QPushButton:hover {
        background: #E2E8F0;
        border-color: #CBD5E1;
    }
    QPushButton:pressed {
        background: #CBD5E1;
    }
    QPushButton:checked {
        background: #EFF6FF;
        color: #1D4ED8;
        border-color: #60A5FA;
        font-weight: 600;
    }
    QPushButton:disabled {
        background: #F8FAFC;
        color: #94A3B8;
        border-color: #E2E8F0;
    }

    QDialogButtonBox QPushButton {
        min-width: 88px;
        min-height: 32px;
        padding: 6px 16px;
        font-weight: 600;
    }

    QPushButton#primaryAccentButton {
        background: #2563EB;
        border: 1px solid #1D4ED8;
        color: #FFFFFF;
        font-weight: 700;
        padding: 5px 11px;
        border-radius: 7px;
    }
    QPushButton#primaryAccentButton:hover {
        background: #1D4ED8;
    }
    QPushButton#primaryAccentButton:pressed {
        background: #1E40AF;
    }
    QPushButton#primaryAccentButton:disabled {
        background: #CBD5E1;
        border-color: #CBD5E1;
        color: #F8FAFC;
    }

    QPushButton#toolbarButton {
        background: #FFFFFF;
        border: 1px solid #CBD5E1;
        border-radius: 6px;
        padding: 4px 6px;
        font-weight: 600;
    }
    QPushButton::menu-indicator {
        image: none;
        width: 0px;
    }
    QPushButton#toolbarButton:hover {
        background: #F1F5F9;
        border-color: #94A3B8;
    }
    QPushButton#toolbarButton:checked {
        background: #DBEAFE;
        border-color: #3B82F6;
        color: #1D4ED8;
    }

    QPushButton#subtleChip {
        background: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 5px;
        padding: 3px 8px;
        font-size: 11px;
        color: #334155;
    }
    QPushButton#subtleChip:hover {
        background: #EFF6FF;
        border-color: #93C5FD;
        color: #1D4ED8;
    }

    QPushButton#inspectorDetailButton {
        background: #EFF6FF;
        border: 1px solid #93C5FD;
        border-radius: 6px;
        color: #1D4ED8;
        padding: 5px 12px;
        font-size: 12px;
        font-weight: 600;
        min-height: 20px;
    }
    QPushButton#inspectorDetailButton:hover {
        background: #DBEAFE;
        border-color: #3B82F6;
        color: #1E40AF;
    }
    QPushButton#inspectorDetailButton:pressed {
        background: #BFDBFE;
        border-color: #2563EB;
    }
    QPushButton#inspectorDetailButton:disabled {
        background: #F8FAFC;
        border-color: #E2E8F0;
        color: #94A3B8;
    }

    /* Segmented Control */
    QFrame#segmentedControl {
        background: #E2E8F0;
        border-radius: 7px;
        padding: 2px;
    }
    QPushButton#segmentButton {
        background: transparent;
        border: 0;
        border-radius: 5px;
        color: #475569;
        padding: 4px 8px;
        font-size: 12px;
        font-weight: 600;
    }
    QPushButton#segmentButton:hover {
        color: #0F172A;
    }
    QPushButton#segmentButton:checked {
        background: #FFFFFF;
        color: #0F172A;
        border: 1px solid #CBD5E1;
    }
    QPushButton#segmentButton:disabled {
        color: #94A3B8;
        background: transparent;
    }

    /* Inputs */
    QLineEdit, QComboBox {
        background: #FFFFFF;
        border: 1px solid #CBD5E1;
        border-radius: 6px;
        padding: 3px 8px;
        min-height: 22px;
        color: #0F172A;
    }
    QSpinBox, QDoubleSpinBox {
        background: #FFFFFF;
        border: 1px solid #CBD5E1;
        border-radius: 6px;
        padding: 3px 4px 3px 6px;
        min-height: 22px;
        color: #0F172A;
    }
    QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
        border-color: #2563EB;
    }
    QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
        background: #F1F5F9;
        color: #94A3B8;
    }
    QSpinBox::up-button, QDoubleSpinBox::up-button {
        subcontrol-origin: border;
        subcontrol-position: top right;
        width: 18px;
        margin: 1px 1px 0px 0px;
        border-left: 1px solid #E2E8F0;
        border-top-right-radius: 5px;
        background: #F8FAFC;
    }
    QSpinBox::down-button, QDoubleSpinBox::down-button {
        subcontrol-origin: border;
        subcontrol-position: bottom right;
        width: 18px;
        margin: 0px 1px 1px 0px;
        border-left: 1px solid #E2E8F0;
        border-top: 1px solid #E2E8F0;
        border-bottom-right-radius: 5px;
        background: #F8FAFC;
    }
    QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
    QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {
        background: #EFF6FF;
    }
    QSpinBox#tableGroupSpin {
        background: #FFFFFF;
        border: 1px solid #94A3B8;
        border-radius: 5px;
        padding: 1px 4px 1px 4px;
        min-height: 20px;
        color: #0F172A;
    }
    QSpinBox#tableGroupSpin:focus {
        border-color: #2563EB;
    }
    QSpinBox#tableGroupSpin::up-button,
    QSpinBox#tableGroupSpin::down-button {
        width: 20px;
        background: #F1F5F9;
        border-left: 1px solid #CBD5E1;
    }
    QSpinBox#tableGroupSpin::up-button {
        margin: 1px 1px 0px 0px;
        border-top-right-radius: 4px;
    }
    QSpinBox#tableGroupSpin::down-button {
        margin: 0px 1px 1px 0px;
        border-top: 1px solid #E2E8F0;
        border-bottom-right-radius: 4px;
    }
    QSpinBox#tableGroupSpin::up-button:hover,
    QSpinBox#tableGroupSpin::down-button:hover {
        background: #DBEAFE;
    }
    QSplitter#dataPointsSplitter::handle:vertical {
        height: 6px;
        margin: 2px 36px;
        background: #CBD5E1;
        border-radius: 3px;
    }
    QSplitter#dataPointsSplitter::handle:vertical:hover {
        background: #60A5FA;
    }
    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
        image: url(__CHEVRON_UP__);
        width: 9px;
        height: 9px;
    }
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
        image: url(__CHEVRON__);
        width: 9px;
        height: 9px;
    }
    QComboBox::drop-down {
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 20px;
        border: 0;
    }
    QComboBox::down-arrow {
        image: url(__CHEVRON__);
        width: 10px;
        height: 10px;
    }

    /* File Tabs */
    QPushButton#docTabButton {
        background: transparent;
        border: 1px solid transparent;
        border-radius: 6px;
        padding: 3px 10px;
        color: #475569;
        font-size: 12px;
    }
    QPushButton#docTabButton:hover {
        background: #E2E8F0;
        color: #0F172A;
    }
    QPushButton#docTabButton:checked {
        background: #FFFFFF;
        border-color: #CBD5E1;
        color: #0F172A;
        font-weight: 600;
    }
    QPushButton#docTabClose {
        background: transparent;
        border: 0;
        color: #64748B;
        padding: 1px 4px;
        border-radius: 4px;
        font-size: 11px;
    }
    QPushButton#docTabClose:hover {
        background: #FEE2E2;
        color: #DC2626;
    }

    /* Series List */
    QListWidget#seriesList {
        background: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 7px;
        padding: 3px;
        outline: 0;
    }
    QListWidget#seriesList::item {
        border-radius: 5px;
        padding: 4px 6px;
        color: #0F172A;
    }
    QListWidget#seriesList::item:selected {
        background: #DBEAFE;
        color: #1E3A8A;
    }
    QListWidget#seriesList::item:hover:!selected {
        background: #EFF6FF;
    }
    QListWidget#seriesList::indicator, QCheckBox::indicator {
        width: 16px;
        height: 16px;
        border-radius: 4px;
    }
    QListWidget#seriesList::indicator:unchecked, QCheckBox::indicator:unchecked {
        background: #FFFFFF;
        border: 1.5px solid #94A3B8;
    }
    QListWidget#seriesList::indicator:unchecked:hover, QCheckBox::indicator:unchecked:hover {
        background: #EFF6FF;
        border-color: #2563EB;
    }
    QListWidget#seriesList::indicator:checked, QCheckBox::indicator:checked {
        background: #2563EB;
        border: 1.5px solid #2563EB;
        image: url(__CHECK__);
    }
    QListWidget#seriesList::indicator:checked:hover, QCheckBox::indicator:checked:hover {
        background: #1D4ED8;
        border-color: #1D4ED8;
    }
    QListWidget#seriesList::indicator:disabled, QCheckBox::indicator:disabled {
        background: #E2E8F0;
        border-color: #CBD5E1;
    }

    /* Marker Grid */
    QPushButton#markerCell {
        background: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 5px;
        padding: 3px 0;
        font-size: 13px;
        min-width: 28px;
        min-height: 24px;
    }
    QPushButton#markerCell:hover {
        background: #EFF6FF;
        border-color: #93C5FD;
    }
    QPushButton#markerCell:checked {
        background: #DBEAFE;
        border-color: #2563EB;
        color: #1D4ED8;
        font-weight: 700;
    }

    /* Toast */
    QLabel#toastBanner {
        background: #0F172A;
        color: #FFFFFF;
        border-radius: 14px;
        padding: 6px 14px;
        font-size: 12px;
        font-weight: 600;
    }

    QCheckBox {
        spacing: 6px;
        color: #1E293B;
    }

    /* Modern Scrollbars */
    QScrollBar:vertical {
        background: transparent;
        border: none;
        width: 10px;
        margin: 2px 2px 2px 0;
    }
    QScrollBar::handle:vertical {
        background: rgba(100, 116, 139, 95);
        border-radius: 4px;
        min-height: 28px;
    }
    QScrollBar::handle:vertical:hover {
        background: rgba(71, 85, 105, 160);
    }
    QScrollBar::handle:vertical:pressed {
        background: rgba(37, 99, 235, 185);
    }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0px;
        width: 0px;
        border: none;
        background: none;
    }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
        background: transparent;
    }

    QScrollBar:horizontal {
        background: transparent;
        border: none;
        height: 10px;
        margin: 0 2px 2px 2px;
    }
    QScrollBar::handle:horizontal {
        background: rgba(100, 116, 139, 95);
        border-radius: 4px;
        min-width: 28px;
    }
    QScrollBar::handle:horizontal:hover {
        background: rgba(71, 85, 105, 160);
    }
    QScrollBar::handle:horizontal:pressed {
        background: rgba(37, 99, 235, 185);
    }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
        height: 0px;
        width: 0px;
        border: none;
        background: none;
    }
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
        background: transparent;
    }

    /* Tables */
    QTableWidget {
        background: #FFFFFF;
        alternate-background-color: #F8FAFC;
        border: 1px solid #E2E8F0;
        border-radius: 6px;
        gridline-color: #E2E8F0;
        color: #0F172A;
        font-size: 12px;
        selection-background-color: #EFF6FF;
        selection-color: #1D4ED8;
    }
    QTableWidget::item:selected {
        background: #EFF6FF;
        color: #1D4ED8;
    }
    QHeaderView::section {
        background: #F8FAFC;
        color: #334155;
        font-size: 11px;
        font-weight: 700;
        border: 0;
        border-right: 1px solid #E2E8F0;
        border-bottom: 1px solid #CBD5E1;
        padding: 4px 6px;
    }
    QAbstractScrollArea::corner {
        background: transparent;
        border: none;
    }
    QToolTip {
        background-color: #FFFFFF;
        color: #0F172A;
        border: 1px solid #CBD5E1;
        border-radius: 5px;
        padding: 4px 8px;
        font-size: 11px;
    }
    """
    return (
        sheet.replace("__FONT_STACK__", font_stack)
        .replace("__CHEVRON__", chevron_path)
        .replace("__CHEVRON_UP__", chevron_up_path)
        .replace("__CHECK__", check_path)
    )
