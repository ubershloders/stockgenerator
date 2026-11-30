#!/usr/bin/env python3
"""
StockMaker GUI - PyQt drag and drop application for generating stock CSVs.
Requires: pip install PyQt6
"""

import sys
import time
from datetime import datetime
from pathlib import Path
from threading import Thread

from PyQt6.QtCore import Qt, pyqtSignal, QObject, QPropertyAnimation, QEasingCurve, QTimer
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QFont, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QTextEdit,
    QFrame,
    QPushButton,
    QGraphicsBlurEffect,
    QFileDialog,
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
)

from main import (
    ADOBE_FIELDNAMES,
    SHUTTERSTOCK_FIELDNAMES,
    generate_image_metadata,
    infer_shutterstock_categories,
    check_ollama_health,
    _load_existing_rows,
    _write_csv,
)

# Rely on Qt's native macOS style for chrome/colors (auto light/dark mode).
# Only the brand accent and the status-dot colors are hardcoded; everything
# else uses QSS palette() roles so it tracks the system appearance.
ACCENT_ORANGE = "#fda029"
ACCENT_GREEN = "#2ecc71"
ACCENT_RED = "#e74c3c"
# macOS system secondary-label gray - legible in both light and dark mode,
# unlike palette(mid) which renders almost invisible against this app's dark base.
MUTED_TEXT = "#8e8e93"


class LogSignals(QObject):
    """Signals for thread-safe logging."""

    message = pyqtSignal(str)
    image_ready = pyqtSignal(str)  # Signal with image file path
    image_done = pyqtSignal()  # Signal that current image finished processing
    processing_finished = pyqtSignal()
    progress_updated = pyqtSignal(int, int)  # current, total
    row_status_updated = pyqtSignal(int, str)  # row index, status text


class DropZone(QFrame):
    """Drag and drop zone for images."""

    def __init__(self, on_files_dropped=None):
        super().__init__()
        self.on_files_dropped = on_files_dropped
        self.setAcceptDrops(True)
        self.is_dragging = False
        self.setMinimumHeight(80)
        self.files_dropped = False

        # Create layout
        self.layout = QVBoxLayout()
        self.layout.setSpacing(8)
        self.layout.setContentsMargins(20, 15, 20, 15)

        # Icon/emoji
        self.icon_label = QLabel("📁")
        self.icon_label.setFont(QFont("", 32))
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.layout.addWidget(self.icon_label)

        # Main text
        self.main_text = QLabel("Drag images here")
        self.main_font = QFont("", 16)
        self.main_font.setBold(True)
        self.main_text.setFont(self.main_font)
        self.main_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.layout.addWidget(self.main_text)

        # Subtitle
        self.subtitle = QLabel("JPG, PNG, GIF, BMP supported")
        self.sub_font = QFont("", 11)
        self.subtitle.setFont(self.sub_font)
        self.subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle.setStyleSheet(f"color: {MUTED_TEXT};")
        self.layout.addWidget(self.subtitle)

        # Browse button (click-to-select alternative to drag-and-drop)
        self.browse_btn = QPushButton("Browse Files…")
        self.browse_btn.setMaximumWidth(160)
        self.browse_btn.clicked.connect(self.browse_files)
        self.layout.addWidget(self.browse_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        # File queue table - playlist-style: #, filename, status columns
        self.file_table = QTableWidget(0, 3)
        self.file_table.setHorizontalHeaderLabels(["#", "File", "Status"])
        self.file_table.verticalHeader().setVisible(False)
        self.file_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.file_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.file_table.setAlternatingRowColors(True)
        self.file_table.setShowGrid(False)
        self.file_table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = self.file_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.file_table.setVisible(False)
        self.file_table.setStyleSheet(
            """
            QTableWidget {
                border: none;
                background-color: transparent;
                gridline-color: transparent;
            }
        """
        )
        self.layout.addWidget(self.file_table)

        self.layout.addStretch()

        self.setLayout(self.layout)
        self.update_style()

    def browse_files(self):
        """Open a native file picker as an alternative to drag-and-drop."""
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "Select images",
            "",
            "Images (*.jpg *.jpeg *.png *.gif *.bmp)",
            options=QFileDialog.Option.DontUseNativeDialog,
        )
        if files and self.on_files_dropped:
            self.on_files_dropped(files)

    def show_file_list(self, files):
        """Populate the queue table with the dropped/selected files."""
        self.files_dropped = True
        self.icon_label.setVisible(False)
        self.main_text.setVisible(False)
        self.subtitle.setVisible(False)
        self.browse_btn.setVisible(False)

        self.file_table.setRowCount(len(files))
        for row, file_path in enumerate(files):
            self.file_table.setItem(row, 0, QTableWidgetItem(str(row + 1)))
            self.file_table.setItem(row, 1, QTableWidgetItem(Path(file_path).name))
            self.file_table.setItem(row, 2, QTableWidgetItem("⏳ Queued"))
        self.file_table.setVisible(True)

    def set_row_status(self, row: int, status: str):
        """Update the status column for a given row (0-indexed)."""
        item = self.file_table.item(row, 2)
        if item is not None:
            item.setText(status)

    def update_style(self):
        """Update the style based on dragging state."""
        border_color = "palette(highlight)" if self.is_dragging else "palette(mid)"
        self.setStyleSheet(
            f"""
            QFrame {{
                border: 2px dashed {border_color};
                border-radius: 12px;
                background-color: palette(base);
            }}
        """
        )

    def dragEnterEvent(self, event: QDragEnterEvent):
        """Handle drag enter."""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.is_dragging = True
            self.update_style()

    def dragLeaveEvent(self, event):
        """Handle drag leave."""
        self.is_dragging = False
        self.update_style()

    def dropEvent(self, event: QDropEvent):
        """Handle drop."""
        self.is_dragging = False
        self.update_style()

        files = []
        for url in event.mimeData().urls():
            file_path = url.toLocalFile()
            files.append(file_path)

        if self.on_files_dropped:
            self.on_files_dropped(files)

        event.acceptProposedAction()


class StockMakerApp(QMainWindow):
    """Main application window."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("StockMaker - Stock Image CSV Generator")
        self.setGeometry(100, 100, 1400, 900)
        self.is_processing = False
        self.cancel_requested = False
        self.current_progress = 0
        self.max_progress = 15000  # 150 seconds in 100ms increments

        # Create signal emitter
        self.log_signals = LogSignals()

        # Create central widget - no stylesheet, so it uses the native window background
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        # Create main layout
        main_layout = QHBoxLayout()
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # Left panel - Drop zone
        left_panel = QFrame()
        left_layout = QVBoxLayout()
        left_layout.setContentsMargins(20, 20, 20, 20)
        left_layout.setSpacing(15)

        # Title
        title = QLabel("StockTAGMaker by ubersholder")
        title_font = QFont("", 24)
        title_font.setBold(True)
        title.setFont(title_font)
        title.setStyleSheet(f"color: {ACCENT_ORANGE};")
        left_layout.addWidget(title)

        # Subtitle
        subtitle = QLabel("Generate CSV files for stock platforms")
        sub_font = QFont("", 12)
        subtitle.setFont(sub_font)
        subtitle.setStyleSheet(f"color: {MUTED_TEXT};")
        left_layout.addWidget(subtitle)
        self.drop_zone = DropZone(on_files_dropped=self.process_files)
        left_layout.addWidget(self.drop_zone, 1)

        # Thumbnail display
        self.thumbnail_label = QLabel()
        self.thumbnail_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumbnail_label.setMinimumHeight(471)
        self.thumbnail_label.setMaximumHeight(471)
        self.thumbnail_label.setMinimumWidth(840)
        self.thumbnail_label.setMaximumWidth(840)
        self.thumbnail_label.setText("Waiting for images…")
        self.thumbnail_label.setScaledContents(True)
        self.thumbnail_label.setStyleSheet(
            f"""
            QLabel {{
                background-color: palette(base);
                border: 1px solid palette(mid);
                border-radius: 8px;
                color: {MUTED_TEXT};
            }}
        """
        )
        left_layout.addWidget(self.thumbnail_label, alignment=Qt.AlignmentFlag.AlignCenter)

        # Info text
        info = QLabel("💡 Tip: Supports multiple images at once")
        left_layout.addWidget(info)

        left_panel.setLayout(left_layout)

        # Right panel - Log
        right_panel = QFrame()
        right_layout = QVBoxLayout()
        right_layout.setContentsMargins(15, 15, 15, 15)
        right_layout.setSpacing(10)

        # LLM Status Indicator (top right) - rendered as a rounded pill
        status_container = QFrame()
        status_container.setStyleSheet(
            """
            QFrame {
                background-color: palette(base);
                border: 1px solid palette(mid);
                border-radius: 14px;
            }
        """
        )
        status_layout = QHBoxLayout()
        status_layout.setContentsMargins(12, 6, 12, 6)
        status_layout.setSpacing(8)

        # Status circle (colored indicator)
        self.status_circle = QLabel("●")
        self.status_circle.setFont(QFont("", 14))
        self.status_circle.setStyleSheet(f"color: {ACCENT_RED};")  # Red by default
        self.status_circle.setFixedWidth(16)

        # Status label
        self.status_label = QLabel("LLM Status: Connecting...")

        status_layout.addWidget(self.status_circle)
        status_layout.addWidget(self.status_label)
        status_layout.addStretch()
        status_container.setLayout(status_layout)
        status_row = QHBoxLayout()
        status_row.addWidget(status_container)
        status_row.addStretch()
        right_layout.addLayout(status_row)

        # Progress bar (hidden until a batch starts) - native macOS chrome
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("%v / %m images")
        right_layout.addWidget(self.progress_bar)

        # Log title
        log_title = QLabel("Processing Log")
        log_font = QFont("", 16)
        log_font.setBold(True)
        log_title.setFont(log_font)
        log_title.setStyleSheet(f"color: {ACCENT_ORANGE};")
        right_layout.addWidget(log_title)

        # Log text - native text edit chrome, just monospace for alignment
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QFont("Menlo", 11))
        right_layout.addWidget(self.log_text, 1)

        # Buttons row - native macOS buttons, no custom chrome
        buttons_row = QHBoxLayout()

        # Clear button
        clear_btn = QPushButton("Clear Log")
        clear_btn.clicked.connect(self.clear_log)
        buttons_row.addWidget(clear_btn)

        # Cancel button (only useful while a batch is running)
        self.cancel_btn = QPushButton("Cancel Processing")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_processing)
        buttons_row.addWidget(self.cancel_btn)
        buttons_row.addStretch()

        right_layout.addLayout(buttons_row)

        right_panel.setLayout(right_layout)

        # Add panels to main layout
        main_layout.addWidget(left_panel, 1)
        main_layout.addWidget(right_panel, 3)

        central_widget.setLayout(main_layout)

        # Connect signal to slot
        self.log_signals.message.connect(self.log_message)
        self.log_signals.image_ready.connect(self.display_thumbnail)
        self.log_signals.image_done.connect(self.unblur_thumbnail)
        self.log_signals.processing_finished.connect(self.on_processing_finished)
        self.log_signals.progress_updated.connect(self.update_progress)
        self.log_signals.row_status_updated.connect(self.drop_zone.set_row_status)

        # Setup LLM health check timer
        self.health_timer = QTimer()
        self.health_timer.timeout.connect(self.update_llm_status)
        self.health_timer.start(2000)  # Check every 2 seconds

        # Initial health check
        self.update_llm_status()

        # Initial log message
        self.log("🚀 StockMaker started")
        self.log("Ready to process images...")
        self.log("")

    def process_files(self, files):
        """Process dropped files."""
        if self.is_processing:
            self.log("⏳ Already processing... please wait.")
            return

        # Filter valid image files
        image_files = []
        for file_path in files:
            path = Path(file_path)
            if path.suffix.lower() in (".jpg", ".jpeg", ".png", ".gif", ".bmp"):
                image_files.append(path)

        if not image_files:
            self.log("❌ No valid image files found.")
            return

        # Display file list in drop zone
        self.drop_zone.show_file_list([str(p) for p in image_files])

        self.log("")
        self.log(f"📸 Found {len(image_files)} image(s). Starting processing...")
        self.log("")

        # Process in background thread
        self.cancel_btn.setEnabled(True)
        self.progress_bar.setVisible(True)
        self.progress_bar.setMaximum(len(image_files))
        self.progress_bar.setValue(0)
        thread = Thread(target=self.process_images, args=(image_files,))
        thread.daemon = True
        thread.start()

    def cancel_processing(self):
        """Request cancellation of the current batch; already-processed images stay saved."""
        if self.is_processing:
            self.cancel_requested = True
            self.cancel_btn.setEnabled(False)
            self.log_signals.message.emit("⏹ Cancelling after current image...")

    def on_processing_finished(self):
        """Reset UI state once a batch finishes or is cancelled."""
        self.cancel_btn.setEnabled(False)
        self.progress_bar.setVisible(False)

    def update_progress(self, current, total):
        """Slot for receiving progress updates from the background thread."""
        self.progress_bar.setMaximum(total)
        self.progress_bar.setValue(current)

    def process_images(self, image_files):
        """Process images and generate CSVs."""
        self.is_processing = True
        self.cancel_requested = False

        # Determine output directory and resume from any previous run so a
        # cancel/crash mid-batch doesn't force re-processing already-done images.
        output_dir = image_files[0].parent
        adobe_csv_path = output_dir / "adobe_stock_upload.csv"
        shutterstock_csv_path = output_dir / "shutterstock_upload.csv"
        adobe_rows = _load_existing_rows(adobe_csv_path)
        shutterstock_rows = _load_existing_rows(shutterstock_csv_path)

        for idx, image_path in enumerate(image_files, 1):
            if self.cancel_requested:
                self.log_signals.message.emit("⏹ Cancelled — progress so far was saved.")
                break

            if image_path.name in adobe_rows:
                self.log_signals.message.emit(
                    f"[{idx}/{len(image_files)}] ⏭ {image_path.name} already processed, skipping"
                )
                self.log_signals.row_status_updated.emit(idx - 1, "⏭ Skipped")
                self.log_signals.progress_updated.emit(idx, len(image_files))
                continue

            try:
                self.log_signals.message.emit(
                    f"[{idx}/{len(image_files)}] 🔄 Processing {image_path.name}..."
                )
                self.log_signals.row_status_updated.emit(idx - 1, "🔄 Processing")

                # Signal to display thumbnail
                self.log_signals.image_ready.emit(str(image_path))

                metadata = generate_image_metadata(str(image_path))
                keywords_list = metadata["keywords"]
                description = metadata["title"]
                categories = infer_shutterstock_categories(keywords_list)
                editorial = metadata.get("editorial", False)

                keywords = ", ".join(keywords_list)

                adobe_rows[image_path.name] = {
                    "Filename": image_path.name,
                    "Title": description,
                    "Keywords": keywords,
                    "Category": "3",
                    "Releases": "Ivan Karpenko",
                }

                shutterstock_rows[image_path.name] = {
                    "Filename": image_path.name,
                    "Description": description,
                    "Keywords": keywords,
                    "Categories": categories,
                    "Editorial": "yes" if editorial else "no",
                    "Mature content": "no",
                    "illustration": "no",
                }

                self.log_signals.message.emit(f"✅ {description}")
                self.log_signals.message.emit(f"   📌 Tags: {len(keywords_list)} keywords")
                self.log_signals.message.emit(f"   📂 Categories: {categories or 'None'}")
                self.log_signals.message.emit("")
                self.log_signals.row_status_updated.emit(idx - 1, "✅ Done")
                self.log_signals.image_done.emit()

            except Exception as e:
                self.log_signals.message.emit(f"❌ Error processing {image_path.name}:")
                self.log_signals.message.emit(f"   {str(e)}")
                self.log_signals.message.emit("")
                self.log_signals.row_status_updated.emit(idx - 1, "❌ Error")
                self.log_signals.image_done.emit()
                self.log_signals.progress_updated.emit(idx, len(image_files))
                continue

            # Write after every image so progress survives a cancel or crash.
            try:
                _write_csv(adobe_csv_path, ADOBE_FIELDNAMES, adobe_rows)
                _write_csv(shutterstock_csv_path, SHUTTERSTOCK_FIELDNAMES, shutterstock_rows)
            except Exception as e:
                self.log_signals.message.emit(f"❌ Error writing CSV files: {e}")
                self.log_signals.message.emit("")

            self.log_signals.progress_updated.emit(idx, len(image_files))

        self.log_signals.message.emit("=" * 60)
        self.log_signals.message.emit("✨ DONE! CSV files generated")
        self.log_signals.message.emit("=" * 60)
        self.log_signals.message.emit(f"📄 Adobe: {adobe_csv_path.name}")
        self.log_signals.message.emit(f"📄 Shutterstock: {shutterstock_csv_path.name}")
        self.log_signals.message.emit(f"📁 Location: {output_dir}")
        self.log_signals.message.emit("")

        self.is_processing = False
        self.log_signals.processing_finished.emit()

    def log(self, message):
        """Append message to log from main thread."""
        current_text = self.log_text.toPlainText()
        timestamp = datetime.now().strftime("%H:%M:%S")
        formatted_msg = f"[{timestamp}] {message}" if message and not message.startswith("=") else message
        new_text = (
            (current_text + formatted_msg + "\n")
            if current_text
            else (formatted_msg + "\n")
        )
        self.log_text.setText(new_text)
        # Scroll to bottom
        self.log_text.verticalScrollBar().setValue(
            self.log_text.verticalScrollBar().maximum()
        )

    def log_message(self, message):
        """Slot for receiving log messages from background thread."""
        self.log(message)

    def display_thumbnail(self, image_path):
        """Display thumbnail with blur-to-clear animation."""
        try:
            pixmap = QPixmap(image_path)

            # Scale to fit thumbnail size (840x471 at 16:9) while maintaining aspect ratio
            scaled_pixmap = pixmap.scaledToWidth(840, Qt.TransformationMode.SmoothTransformation)

            # If height is still larger than container, scale by height
            if scaled_pixmap.height() > 471:
                scaled_pixmap = pixmap.scaledToHeight(471, Qt.TransformationMode.SmoothTransformation)

            # Set the pixmap
            self.thumbnail_label.setPixmap(scaled_pixmap)

            # Apply heavy blur; stays blurry until unblur_thumbnail() is called
            # once processing for this image actually finishes.
            self.blur_effect = QGraphicsBlurEffect()
            self.blur_effect.setBlurRadius(24)
            self.thumbnail_label.setGraphicsEffect(self.blur_effect)
            self.thumbnail_shown_at = time.monotonic()

        except Exception as e:
            self.thumbnail_label.setText(f"Error loading image")

    # Processing can finish in well under this, so without a floor the blur
    # never gets a frame on screen and the animation looks like it "doesn't work".
    MIN_BLUR_VISIBLE_MS = 350

    def unblur_thumbnail(self):
        """Animate the current thumbnail from blurry to sharp."""
        if not hasattr(self, "blur_effect") or self.blur_effect is None:
            return
        elapsed_ms = (time.monotonic() - getattr(self, "thumbnail_shown_at", 0)) * 1000
        remaining_ms = max(0, int(self.MIN_BLUR_VISIBLE_MS - elapsed_ms))
        QTimer.singleShot(remaining_ms, self._start_unblur_animation)

    def _start_unblur_animation(self):
        if not hasattr(self, "blur_effect") or self.blur_effect is None:
            return
        self.blur_animation = QPropertyAnimation(self.blur_effect, b"blurRadius")
        self.blur_animation.setDuration(400)
        self.blur_animation.setStartValue(self.blur_effect.blurRadius())
        self.blur_animation.setEndValue(0)
        self.blur_animation.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self.blur_animation.start()

    def clear_log(self):
        """Clear the log text."""
        self.log_text.clear()
        self.log("📝 Log cleared")

    def update_llm_status(self):
        """Update LLM health status indicator."""
        is_healthy = check_ollama_health()

        if is_healthy:
            self.status_circle.setStyleSheet(f"color: {ACCENT_GREEN};")
            self.status_label.setText("LLM Status: Online")
        else:
            self.status_circle.setStyleSheet(f"color: {ACCENT_RED};")
            self.status_label.setText("LLM Status: Offline — run 'ollama serve'")


def main():
    """Main entry point."""
    app = QApplication(sys.argv)
    app.setApplicationName("StockMaker")  # used for the native menu bar title
    window = StockMakerApp()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
