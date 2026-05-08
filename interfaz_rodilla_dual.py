import csv
import math
import os
import random
import sys
import time
from collections import deque
from datetime import datetime

import pyqtgraph as pg
import serial
from serial.tools import list_ports

from PyQt5.QtCore import Qt, QTimer, QRectF
from PyQt5.QtGui import QColor, QFont, QPainter, QPen, QBrush
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QProgressBar,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

APP_TITLE = "Sistema de Rehabilitacion de Rodilla con Biofeedback"
DATA_DIR = "sesiones"
SERIAL_BAUD = 115200
PLOT_SECONDS = 10
TIMER_MS = 20
MAX_KNEE_DISPLAY_DEG = 100.0
REST_THRESHOLD_DEG = 10.0

LEVELS = {
    "Nivel 1 - Basico": {
        "target_min": 30,
        "target_max": 45,
        "hold_seconds": 1.0,
        "reps_goal": 8,
        "emg_min": 15,
    },
    "Nivel 2 - Intermedio": {
        "target_min": 45,
        "target_max": 65,
        "hold_seconds": 1.5,
        "reps_goal": 10,
        "emg_min": 20,
    },
    "Nivel 3 - Avanzado": {
        "target_min": 65,
        "target_max": 85,
        "hold_seconds": 2.0,
        "reps_goal": 12,
        "emg_min": 25,
    },
}


def ensure_data_dir():
    os.makedirs(DATA_DIR, exist_ok=True)


class SessionState:
    def __init__(self):
        self.reset_all()

    def reset_all(self):
        self.active = False
        self.patient_id = ""
        self.patient_name = ""
        self.level_name = list(LEVELS.keys())[0]
        self.start_datetime = None
        self.samples = []
        self.reps_completed = 0
        self.rep_armed = True
        self.rep_hold_start = None
        self.angle_max = 0.0
        self.emg_max = 0.0
        self.good_zone_time = 0.0
        self.last_sample_timestamp = None
        self.score = 0
        self.last_rep_completed_at = None


class DemoGenerator:
    def __init__(self):
        self.t0 = time.time()

    def next_sample(self):
        t = time.time() - self.t0
        phase = math.sin(t * 1.05)
        knee = 12 + 58 * max(0.0, phase)
        knee += random.uniform(-2.0, 2.0)
        knee = max(0.0, knee)

        emg_pct = 10 + 18 * max(0.0, phase) + 25 * max(0.0, math.sin(t * 1.05 + 0.3))
        emg_pct += random.uniform(-4.0, 4.0)
        emg_pct = max(0.0, min(100.0, emg_pct))

        emg_env = emg_pct * 1.8
        emg_raw = int(512 + 70 * math.sin(t * 6.5) + random.uniform(-14, 14))
        millis = int(t * 1000)
        return millis, emg_raw, emg_env, emg_pct, knee


class PatientGameCanvas(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(440)
        self.knee_deg = 0.0
        self.target_min = 30.0
        self.target_max = 45.0
        self.zone_color = "#22c55e"
        self.message = "Prepárate"

    def set_state(self, knee_deg, target_min, target_max, zone_color, message):
        self.knee_deg = max(0.0, min(MAX_KNEE_DISPLAY_DEG, knee_deg))
        self.target_min = target_min
        self.target_max = target_max
        self.zone_color = zone_color
        self.message = message
        self.update()

    def deg_to_y(self, rect, deg):
        ratio = max(0.0, min(1.0, deg / MAX_KNEE_DISPLAY_DEG))
        return rect.top() + ratio * rect.height()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(self.rect(), QColor("#020617"))

        lane_w = min(180, int(self.width() * 0.22))
        lane_rect = QRectF((self.width() - lane_w) / 2, 40, lane_w, self.height() - 100)

        painter.setPen(QPen(QColor("#475569"), 2))
        painter.setBrush(QBrush(QColor("#0f172a")))
        painter.drawRoundedRect(lane_rect, 24, 24)

        target_top = self.deg_to_y(lane_rect, self.target_min)
        target_bottom = self.deg_to_y(lane_rect, self.target_max)
        target_rect = QRectF(lane_rect.left() + 12, target_top, lane_rect.width() - 24, max(18, target_bottom - target_top))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor("#14532d")))
        painter.drawRoundedRect(target_rect, 18, 18)

        for deg, label in ((0, "0°"), (25, "25°"), (50, "50°"), (75, "75°"), (100, "100°")):
            y = self.deg_to_y(lane_rect, deg)
            painter.setPen(QPen(QColor("#64748b"), 1))
            painter.drawLine(int(lane_rect.left()) - 14, int(y), int(lane_rect.left()) - 2, int(y))
            painter.setPen(QColor("#94a3b8"))
            painter.setFont(QFont("Arial", 10, QFont.Bold))
            painter.drawText(20, int(y) + 4, label)

        player_y = self.deg_to_y(lane_rect, self.knee_deg)
        player_x = lane_rect.center().x()
        painter.setPen(QPen(QColor("#e2e8f0"), 3))
        painter.setBrush(QBrush(QColor(self.zone_color)))
        painter.drawEllipse(QRectF(player_x - 26, player_y - 26, 52, 52))

        painter.setFont(QFont("Arial", 13, QFont.Bold))
        painter.setPen(QColor("#f8fafc"))
        painter.drawText(QRectF(0, self.height() - 48, self.width(), 32), Qt.AlignCenter, f"Ángulo actual: {self.knee_deg:.1f}°")


class PatientGameWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Vista del paciente - Juego terapéutico")
        self.setMinimumSize(900, 700)
        self.build_ui()
        self.apply_theme()

    def build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        self.title_label = QLabel("Juego terapéutico de sentadilla")
        self.title_label.setAlignment(Qt.AlignCenter)
        self.title_label.setObjectName("GameTitle")
        layout.addWidget(self.title_label)

        self.message_label = QLabel("Prepárate")
        self.message_label.setAlignment(Qt.AlignCenter)
        self.message_label.setWordWrap(True)
        self.message_label.setObjectName("MessageLabel")
        layout.addWidget(self.message_label)

        metrics = QHBoxLayout()
        metrics.setSpacing(12)
        self.patient_reps_label = self.make_metric_card("Repeticiones", "0 / 0")
        self.patient_score_label = self.make_metric_card("Puntaje", "0")
        self.patient_emg_label = self.make_metric_card("Activación", "0.0 %")
        metrics.addWidget(self.patient_reps_label[0], 1)
        metrics.addWidget(self.patient_score_label[0], 1)
        metrics.addWidget(self.patient_emg_label[0], 1)
        layout.addLayout(metrics)

        center = QHBoxLayout()
        center.setSpacing(16)
        self.canvas = PatientGameCanvas()
        center.addWidget(self.canvas, 3)

        right = QVBoxLayout()
        right.setSpacing(12)

        self.zone_label = QLabel("Zona objetivo: 30° - 45°")
        self.zone_label.setAlignment(Qt.AlignCenter)
        self.zone_label.setObjectName("SideBadge")
        right.addWidget(self.zone_label)

        self.hold_label = QLabel("Mantén la posición")
        self.hold_label.setAlignment(Qt.AlignCenter)
        self.hold_label.setObjectName("SideBadge")
        right.addWidget(self.hold_label)

        self.hold_bar = QProgressBar()
        self.hold_bar.setRange(0, 100)
        self.hold_bar.setValue(0)
        self.hold_bar.setTextVisible(True)
        right.addWidget(self.hold_bar)

        self.goal_label = QLabel("Progreso del nivel")
        self.goal_label.setAlignment(Qt.AlignCenter)
        self.goal_label.setObjectName("SideBadge")
        right.addWidget(self.goal_label)

        self.goal_bar = QProgressBar()
        self.goal_bar.setRange(0, 100)
        self.goal_bar.setValue(0)
        self.goal_bar.setTextVisible(True)
        right.addWidget(self.goal_bar)

        self.status_badge = QLabel("ESPERANDO")
        self.status_badge.setAlignment(Qt.AlignCenter)
        self.status_badge.setObjectName("StatusBadgePatient")
        right.addWidget(self.status_badge)
        right.addStretch(1)

        center.addLayout(right, 2)
        layout.addLayout(center, 1)

    def make_metric_card(self, title, value):
        frame = QFrame()
        frame.setObjectName("PatientMetricCard")
        vbox = QVBoxLayout(frame)
        vbox.setContentsMargins(12, 12, 12, 12)
        vbox.setSpacing(6)

        title_label = QLabel(title)
        title_label.setObjectName("PatientMetricTitle")
        title_label.setAlignment(Qt.AlignCenter)
        value_label = QLabel(value)
        value_label.setObjectName("PatientMetricValue")
        value_label.setAlignment(Qt.AlignCenter)
        vbox.addWidget(title_label)
        vbox.addWidget(value_label)
        return frame, value_label

    def apply_theme(self):
        self.setStyleSheet(
            """
            QWidget { background-color: #020617; color: #f8fafc; font-size: 16px; }
            QLabel#GameTitle { font-size: 30px; font-weight: 800; color: #f8fafc; }
            QLabel#MessageLabel {
                font-size: 28px;
                font-weight: 800;
                padding: 14px;
                border-radius: 18px;
                background-color: #0f172a;
                border: 1px solid #334155;
            }
            QFrame#PatientMetricCard {
                background-color: #0f172a;
                border: 1px solid #334155;
                border-radius: 18px;
            }
            QLabel#PatientMetricTitle { color: #cbd5e1; font-weight: 700; }
            QLabel#PatientMetricValue { color: #ffffff; font-size: 28px; font-weight: 800; }
            QLabel#SideBadge {
                background-color: #0f172a;
                border: 1px solid #334155;
                border-radius: 14px;
                padding: 12px;
                font-weight: 700;
            }
            QLabel#StatusBadgePatient {
                background-color: #1e293b;
                border-radius: 14px;
                padding: 14px;
                font-size: 22px;
                font-weight: 800;
            }
            QProgressBar {
                border: 1px solid #475569;
                border-radius: 12px;
                text-align: center;
                background-color: #0f172a;
                min-height: 28px;
                font-weight: 700;
            }
            QProgressBar::chunk { background-color: #22c55e; border-radius: 10px; }
            """
        )

    def update_feedback(self, feedback):
        self.message_label.setText(feedback["message"])
        self.message_label.setStyleSheet(
            f"font-size: 28px; font-weight: 800; padding: 14px; border-radius: 18px;"
            f"background-color: {feedback['message_bg']}; color: #f8fafc; border: 1px solid #334155;"
        )
        self.canvas.set_state(
            feedback["knee_deg"],
            feedback["target_min"],
            feedback["target_max"],
            feedback["status_color"],
            feedback["message"],
        )
        self.zone_label.setText(
            f"Zona objetivo: {feedback['target_min']}° - {feedback['target_max']}°"
        )
        self.hold_label.setText(
            f"Mantén {feedback['hold_seconds']:.1f} s | progreso {feedback['hold_progress']}%"
        )
        self.hold_bar.setValue(feedback["hold_progress"])
        self.goal_bar.setValue(feedback["goal_progress"])
        self.patient_reps_label[1].setText(
            f"{feedback['reps_completed']} / {feedback['reps_goal']}"
        )
        self.patient_score_label[1].setText(str(feedback["score"]))
        self.patient_emg_label[1].setText(f"{feedback['emg_pct']:.1f} %")
        self.status_badge.setText(feedback["status_text"])
        self.status_badge.setStyleSheet(
            f"background-color: {feedback['status_color']}; color: #f8fafc; padding: 14px;"
            f"border-radius: 14px; font-size: 22px; font-weight: 800;"
        )


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        ensure_data_dir()
        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(1500, 930)

        self.serial_port = None
        self.demo_mode = False
        self.demo = DemoGenerator()
        self.session = SessionState()
        self.patient_window = PatientGameWindow()

        self.time_data = deque(maxlen=int(PLOT_SECONDS * 1000 / TIMER_MS) + 5)
        self.emg_data = deque(maxlen=int(PLOT_SECONDS * 1000 / TIMER_MS) + 5)
        self.knee_data = deque(maxlen=int(PLOT_SECONDS * 1000 / TIMER_MS) + 5)

        self.last_game_status = "ESPERANDO"
        self.current_zone_color = "#475569"

        self.build_ui()
        self.apply_theme()
        self.refresh_ports()
        self.sync_patient_window_boot()

        self.timer = QTimer()
        self.timer.timeout.connect(self.read_stream)
        self.timer.start(TIMER_MS)

    def build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(14, 14, 14, 14)
        main_layout.setSpacing(12)

        title = QLabel(APP_TITLE)
        title.setObjectName("TitleLabel")
        title.setAlignment(Qt.AlignCenter)
        main_layout.addWidget(title)

        top_grid = QGridLayout()
        top_grid.setHorizontalSpacing(12)
        top_grid.setVerticalSpacing(12)
        main_layout.addLayout(top_grid, stretch=0)

        top_grid.addWidget(self.build_connection_group(), 0, 0)
        top_grid.addWidget(self.build_patient_group(), 0, 1)
        top_grid.addWidget(self.build_game_group(), 0, 2)

        metrics_layout = QHBoxLayout()
        metrics_layout.setSpacing(12)
        metrics_layout.addWidget(self.metric_card("Ángulo de rodilla", "0.0 °", "#38bdf8"), 1)
        metrics_layout.addWidget(self.metric_card("EMG activación", "0.0 %", "#a78bfa"), 1)
        metrics_layout.addWidget(self.metric_card("Estado", "ESPERANDO", "#f59e0b"), 1)
        metrics_layout.addWidget(self.metric_card("Puntaje", "0", "#22c55e"), 1)
        main_layout.addLayout(metrics_layout)

        bar_layout = QHBoxLayout()
        bar_layout.setSpacing(12)
        self.knee_bar = self.make_progress_bar()
        self.emg_bar = self.make_progress_bar()
        self.goal_bar = self.make_progress_bar()
        self.hold_bar = self.make_progress_bar()
        bar_layout.addWidget(self.wrap_progress("Profundidad de sentadilla", self.knee_bar), 1)
        bar_layout.addWidget(self.wrap_progress("Activación muscular", self.emg_bar), 1)
        bar_layout.addWidget(self.wrap_progress("Sostén de la repetición", self.hold_bar), 1)
        bar_layout.addWidget(self.wrap_progress("Progreso del nivel", self.goal_bar), 1)
        main_layout.addLayout(bar_layout)

        plots_layout = QHBoxLayout()
        plots_layout.setSpacing(12)

        self.emg_plot = pg.PlotWidget()
        self.knee_plot = pg.PlotWidget()
        self.configure_plot(self.emg_plot, "EMG procesado (envolvente)", "Tiempo", "%")
        self.configure_plot(self.knee_plot, "Ángulo de rodilla", "Tiempo", "°")
        self.emg_curve = self.emg_plot.plot(pen=pg.mkPen(width=3, color="#a78bfa"))
        self.knee_curve = self.knee_plot.plot(pen=pg.mkPen(width=3, color="#38bdf8"))
        self.target_region = pg.LinearRegionItem(values=(30, 45), orientation='horizontal', brush=(34, 197, 94, 40))
        self.target_region.setMovable(False)
        self.knee_plot.addItem(self.target_region)

        plots_layout.addWidget(self.emg_plot, 1)
        plots_layout.addWidget(self.knee_plot, 1)
        main_layout.addLayout(plots_layout, stretch=1)

        footer = QLabel(
            "Comandos: Calibrar envía 'c' al Arduino. Reset EMG envía 'r'.\n"
            "Formato esperado desde el Mega: millis,emg_raw,emg_env,emg_pct,knee_deg"
        )
        footer.setObjectName("FooterLabel")
        main_layout.addWidget(footer)

    def build_connection_group(self):
        group = QGroupBox("Conexión")
        layout = QGridLayout(group)

        self.port_combo = QComboBox()
        self.refresh_btn = QPushButton("Actualizar puertos")
        self.connect_btn = QPushButton("Conectar")
        self.disconnect_btn = QPushButton("Desconectar")
        self.demo_btn = QPushButton("Modo demo")
        self.calibrate_btn = QPushButton("Calibrar")
        self.reset_emg_btn = QPushButton("Reset EMG")

        self.connection_status = QLabel("Desconectado")
        self.connection_status.setObjectName("StatusBadge")

        self.refresh_btn.clicked.connect(self.refresh_ports)
        self.connect_btn.clicked.connect(self.connect_serial)
        self.disconnect_btn.clicked.connect(self.disconnect_serial)
        self.demo_btn.clicked.connect(self.enable_demo_mode)
        self.calibrate_btn.clicked.connect(lambda: self.send_command("c"))
        self.reset_emg_btn.clicked.connect(lambda: self.send_command("r"))

        layout.addWidget(QLabel("Puerto:"), 0, 0)
        layout.addWidget(self.port_combo, 0, 1, 1, 2)
        layout.addWidget(self.refresh_btn, 1, 0)
        layout.addWidget(self.connect_btn, 1, 1)
        layout.addWidget(self.disconnect_btn, 1, 2)
        layout.addWidget(self.demo_btn, 2, 0)
        layout.addWidget(self.calibrate_btn, 2, 1)
        layout.addWidget(self.reset_emg_btn, 2, 2)
        layout.addWidget(QLabel("Estado:"), 3, 0)
        layout.addWidget(self.connection_status, 3, 1, 1, 2)
        return group

    def build_patient_group(self):
        group = QGroupBox("Paciente y sesión")
        layout = QFormLayout(group)

        self.patient_id_input = QLineEdit()
        self.patient_name_input = QLineEdit()
        self.therapist_input = QLineEdit()
        self.notes_input = QLineEdit()
        self.reps_goal_box = QSpinBox()
        self.reps_goal_box.setRange(1, 50)
        self.reps_goal_box.setValue(LEVELS[list(LEVELS.keys())[0]]["reps_goal"])

        layout.addRow("ID paciente:", self.patient_id_input)
        layout.addRow("Nombre:", self.patient_name_input)
        layout.addRow("Terapeuta:", self.therapist_input)
        layout.addRow("Notas:", self.notes_input)
        layout.addRow("Meta reps:", self.reps_goal_box)
        return group

    def build_game_group(self):
        group = QGroupBox("Juego terapéutico")
        layout = QGridLayout(group)

        self.level_combo = QComboBox()
        self.level_combo.addItems(LEVELS.keys())
        self.level_combo.currentTextChanged.connect(self.on_level_changed)

        self.start_btn = QPushButton("Iniciar sesión")
        self.stop_btn = QPushButton("Detener sesión")
        self.save_btn = QPushButton("Guardar resumen")
        self.clear_btn = QPushButton("Limpiar gráficas")
        self.patient_view_btn = QPushButton("Abrir vista paciente")
        self.patient_full_btn = QPushButton("Paciente fullscreen")

        self.start_btn.clicked.connect(self.start_session)
        self.stop_btn.clicked.connect(self.stop_session)
        self.save_btn.clicked.connect(self.save_session_summary)
        self.clear_btn.clicked.connect(self.clear_plots)
        self.patient_view_btn.clicked.connect(self.open_patient_view)
        self.patient_full_btn.clicked.connect(self.open_patient_view_fullscreen)

        self.level_info = QLabel(self.level_text(self.level_combo.currentText()))
        self.level_info.setWordWrap(True)

        layout.addWidget(QLabel("Nivel:"), 0, 0)
        layout.addWidget(self.level_combo, 0, 1, 1, 2)
        layout.addWidget(self.level_info, 1, 0, 1, 3)
        layout.addWidget(self.start_btn, 2, 0)
        layout.addWidget(self.stop_btn, 2, 1)
        layout.addWidget(self.save_btn, 2, 2)
        layout.addWidget(self.clear_btn, 3, 0)
        layout.addWidget(self.patient_view_btn, 3, 1)
        layout.addWidget(self.patient_full_btn, 3, 2)
        return group

    def metric_card(self, title, value, accent):
        frame = QFrame()
        frame.setObjectName("MetricCard")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(6)

        title_label = QLabel(title)
        title_label.setObjectName("MetricTitle")
        value_label = QLabel(value)
        value_label.setStyleSheet(f"color: {accent};")
        value_label.setObjectName("MetricValue")
        value_label.setAlignment(Qt.AlignCenter)

        layout.addWidget(title_label)
        layout.addWidget(value_label)

        if title == "Ángulo de rodilla":
            self.angle_value_label = value_label
        elif title == "EMG activación":
            self.emg_value_label = value_label
        elif title == "Estado":
            self.status_value_label = value_label
        elif title == "Puntaje":
            self.score_value_label = value_label

        return frame

    def make_progress_bar(self):
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(0)
        bar.setTextVisible(True)
        return bar

    def wrap_progress(self, title, widget):
        group = QGroupBox(title)
        layout = QVBoxLayout(group)
        layout.addWidget(widget)
        return group

    def configure_plot(self, plot_widget, title, bottom_label, left_label):
        plot_widget.setBackground("#111827")
        plot_widget.showGrid(x=True, y=True, alpha=0.25)
        plot_widget.setTitle(title, color="#e5e7eb", size="14pt")
        plot_widget.setLabel("bottom", bottom_label, color="#cbd5e1")
        plot_widget.setLabel("left", left_label, color="#cbd5e1")
        plot_widget.getAxis("left").setTextPen(pg.mkPen(color="#cbd5e1"))
        plot_widget.getAxis("bottom").setTextPen(pg.mkPen(color="#cbd5e1"))

    def apply_theme(self):
        self.setStyleSheet(
            """
            QWidget {
                background-color: #0f172a;
                color: #e5e7eb;
                font-size: 13px;
            }
            QGroupBox {
                border: 1px solid #334155;
                border-radius: 12px;
                margin-top: 10px;
                padding-top: 12px;
                font-weight: 600;
                background-color: #111827;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 4px;
                color: #f8fafc;
            }
            QPushButton {
                background-color: #1d4ed8;
                border: none;
                border-radius: 10px;
                padding: 10px 14px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #2563eb;
            }
            QPushButton:pressed {
                background-color: #1e40af;
            }
            QLineEdit, QComboBox, QSpinBox {
                background-color: #1e293b;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 8px;
                color: #f8fafc;
            }
            QLabel#TitleLabel {
                font-size: 28px;
                font-weight: 800;
                color: #f8fafc;
                padding: 6px;
            }
            QLabel#FooterLabel {
                color: #94a3b8;
                padding-top: 4px;
            }
            QLabel#StatusBadge {
                border-radius: 8px;
                background-color: #7c2d12;
                padding: 8px;
                font-weight: 700;
                color: #ffedd5;
            }
            QFrame#MetricCard {
                background-color: #111827;
                border: 1px solid #334155;
                border-radius: 16px;
            }
            QLabel#MetricTitle {
                color: #cbd5e1;
                font-size: 14px;
                font-weight: 600;
            }
            QLabel#MetricValue {
                font-size: 30px;
                font-weight: 800;
            }
            QProgressBar {
                border: 1px solid #475569;
                border-radius: 10px;
                text-align: center;
                background-color: #1e293b;
                min-height: 28px;
                font-weight: 700;
            }
            """
        )
        self.update_progress_color(self.knee_bar, "#38bdf8")
        self.update_progress_color(self.emg_bar, "#a78bfa")
        self.update_progress_color(self.goal_bar, "#22c55e")
        self.update_progress_color(self.hold_bar, "#22c55e")

    def update_progress_color(self, bar, color):
        bar.setStyleSheet(
            f"QProgressBar::chunk {{ background-color: {color}; border-radius: 8px; }}"
        )

    def refresh_ports(self):
        self.port_combo.clear()
        ports = [p.device for p in list_ports.comports()]
        self.port_combo.addItems(ports)
        if not ports:
            self.port_combo.addItem("SIN_PUERTOS")

    def connect_serial(self):
        port = self.port_combo.currentText().strip()
        if not port or port == "SIN_PUERTOS":
            QMessageBox.warning(self, "Puerto", "No hay puertos seriales disponibles.")
            return

        try:
            self.serial_port = serial.Serial(port, SERIAL_BAUD, timeout=0.01)
            time.sleep(1.5)
            self.demo_mode = False
            self.connection_status.setText(f"Conectado: {port}")
            self.connection_status.setStyleSheet(
                "background-color: #14532d; color: #dcfce7; padding: 8px; border-radius: 8px; font-weight: 700;"
            )
        except Exception as e:
            QMessageBox.critical(self, "Error serial", f"No se pudo conectar:\n{e}")

    def disconnect_serial(self):
        if self.serial_port and self.serial_port.is_open:
            self.serial_port.close()
        self.serial_port = None
        self.demo_mode = False
        self.connection_status.setText("Desconectado")
        self.connection_status.setStyleSheet(
            "background-color: #7c2d12; color: #ffedd5; padding: 8px; border-radius: 8px; font-weight: 700;"
        )

    def enable_demo_mode(self):
        self.disconnect_serial()
        self.demo_mode = True
        self.connection_status.setText("Modo demo")
        self.connection_status.setStyleSheet(
            "background-color: #1d4ed8; color: #dbeafe; padding: 8px; border-radius: 8px; font-weight: 700;"
        )

    def send_command(self, cmd):
        if self.serial_port and self.serial_port.is_open:
            self.serial_port.write((cmd + "\n").encode("utf-8"))
        elif self.demo_mode:
            self.show_message("Info", f"Modo demo: comando '{cmd}' simulado.")
        else:
            QMessageBox.warning(self, "Conexión", "Debes conectar el Arduino o usar modo demo.")

    def on_level_changed(self, level_name):
        self.level_info.setText(self.level_text(level_name))
        level = LEVELS[level_name]
        self.reps_goal_box.setValue(level["reps_goal"])
        self.target_region.setRegion((level["target_min"], level["target_max"]))
        self.sync_patient_window_boot()

    def level_text(self, level_name):
        level = LEVELS[level_name]
        return (
            f"Objetivo: {level['target_min']}° a {level['target_max']}° | "
            f"Sostener: {level['hold_seconds']} s | "
            f"Meta: {level['reps_goal']} reps | "
            f"EMG mínimo: {level['emg_min']}%"
        )

    def open_patient_view(self):
        self.patient_window.showNormal()
        self.patient_window.raise_()
        self.patient_window.activateWindow()

    def open_patient_view_fullscreen(self):
        self.patient_window.showFullScreen()
        self.patient_window.raise_()
        self.patient_window.activateWindow()

    def sync_patient_window_boot(self):
        level = LEVELS[self.level_combo.currentText()]
        feedback = {
            "message": "Prepárate y baja cuando inicie el juego",
            "message_bg": "#0f172a",
            "knee_deg": 0.0,
            "target_min": level["target_min"],
            "target_max": level["target_max"],
            "status_color": "#334155",
            "status_text": "ESPERANDO",
            "hold_progress": 0,
            "goal_progress": 0,
            "reps_completed": self.session.reps_completed,
            "reps_goal": self.reps_goal_box.value(),
            "score": self.session.score,
            "emg_pct": 0.0,
            "hold_seconds": level["hold_seconds"],
        }
        self.patient_window.update_feedback(feedback)

    def start_session(self):
        if not (self.demo_mode or (self.serial_port and self.serial_port.is_open)):
            QMessageBox.warning(self, "Conexión", "Conecta el Arduino o activa modo demo.")
            return

        patient_id = self.patient_id_input.text().strip() or "SIN_ID"
        patient_name = self.patient_name_input.text().strip() or "Paciente"

        self.session.reset_all()
        self.session.active = True
        self.session.patient_id = patient_id
        self.session.patient_name = patient_name
        self.session.level_name = self.level_combo.currentText()
        self.session.start_datetime = datetime.now()
        self.score_value_label.setText("0")
        self.status_value_label.setText("ACTIVO")
        self.status_value_label.setStyleSheet("color: #22c55e;")
        self.sync_patient_window_boot()
        self.show_message("Sesión", "Sesión iniciada.")

    def stop_session(self):
        self.session.active = False
        self.status_value_label.setText("DETENIDO")
        self.status_value_label.setStyleSheet("color: #f59e0b;")
        self.show_message("Sesión", "Sesión detenida.")

    def clear_plots(self):
        self.time_data.clear()
        self.emg_data.clear()
        self.knee_data.clear()
        self.emg_curve.setData([], [])
        self.knee_curve.setData([], [])
        self.knee_bar.setValue(0)
        self.emg_bar.setValue(0)
        self.hold_bar.setValue(0)
        self.goal_bar.setValue(0)
        self.angle_value_label.setText("0.0 °")
        self.emg_value_label.setText("0.0 %")
        self.status_value_label.setText("ESPERANDO")
        self.score_value_label.setText("0")
        self.sync_patient_window_boot()

    def read_stream(self):
        if self.demo_mode:
            sample = self.demo.next_sample()
            self.handle_sample(*sample)
            return

        if not (self.serial_port and self.serial_port.is_open):
            return

        try:
            while self.serial_port.in_waiting:
                line = self.serial_port.readline().decode("utf-8", errors="ignore").strip()
                if not line:
                    break
                if line.startswith("INFO") or line.startswith("EVENT"):
                    continue

                parts = line.split(",")
                if len(parts) != 5:
                    continue

                millis = int(float(parts[0]))
                emg_raw = int(float(parts[1]))
                emg_env = float(parts[2])
                emg_pct = float(parts[3])
                knee_deg = float(parts[4])
                self.handle_sample(millis, emg_raw, emg_env, emg_pct, knee_deg)
        except Exception as e:
            self.disconnect_serial()
            QMessageBox.critical(self, "Error de lectura", f"Se perdió la comunicación:\n{e}")

    def handle_sample(self, millis, emg_raw, emg_env, emg_pct, knee_deg):
        t = millis / 1000.0
        if knee_deg < 0:
            knee_deg = 0.0

        self.time_data.append(t)
        self.emg_data.append(emg_pct)
        self.knee_data.append(knee_deg)

        self.emg_curve.setData(list(self.time_data), list(self.emg_data))
        self.knee_curve.setData(list(self.time_data), list(self.knee_data))

        self.angle_value_label.setText(f"{knee_deg:.1f} °")
        self.emg_value_label.setText(f"{emg_pct:.1f} %")
        self.knee_bar.setValue(max(0, min(100, int((knee_deg / MAX_KNEE_DISPLAY_DEG) * 100))))
        self.emg_bar.setValue(max(0, min(100, int(emg_pct))))

        feedback = self.update_game_logic(t, emg_raw, emg_env, emg_pct, knee_deg)
        self.patient_window.update_feedback(feedback)

        if self.session.active:
            self.session.angle_max = max(self.session.angle_max, knee_deg)
            self.session.emg_max = max(self.session.emg_max, emg_pct)
            self.session.samples.append({
                "timestamp_s": round(t, 3),
                "emg_raw": emg_raw,
                "emg_env": round(emg_env, 3),
                "emg_pct": round(emg_pct, 3),
                "knee_deg": round(knee_deg, 3),
                "status": self.last_game_status,
                "score": self.session.score,
            })

    def update_game_logic(self, t, emg_raw, emg_env, emg_pct, knee_deg):
        level = LEVELS[self.level_combo.currentText()]
        target_min = level["target_min"]
        target_max = level["target_max"]
        emg_min = level["emg_min"]
        reps_goal = self.reps_goal_box.value()
        hold_seconds = level["hold_seconds"]

        in_target = target_min <= knee_deg <= target_max
        near_low = (target_min - 5) <= knee_deg < target_min
        near_high = target_max < knee_deg <= (target_max + 5)
        too_low = knee_deg < (target_min - 5)
        too_high = knee_deg > (target_max + 5)
        emg_ok = emg_pct >= emg_min

        dt = 0.0
        if self.session.last_sample_timestamp is not None:
            dt = max(0.0, t - self.session.last_sample_timestamp)

        if self.session.active and in_target and emg_ok:
            self.session.good_zone_time += dt

        rep_completed_now = False
        hold_progress = 0
        held = 0.0

        if knee_deg <= REST_THRESHOLD_DEG:
            self.session.rep_armed = True
            self.session.rep_hold_start = None
        elif self.session.rep_armed and in_target and emg_ok:
            if self.session.rep_hold_start is None:
                self.session.rep_hold_start = t
            held = max(0.0, t - self.session.rep_hold_start)
            hold_progress = int(min(100, (held / hold_seconds) * 100))
            if held >= hold_seconds:
                if self.session.active:
                    self.session.reps_completed += 1
                    self.session.score += 100
                    self.session.last_rep_completed_at = t
                rep_completed_now = True
                hold_progress = 100
                self.session.rep_armed = False
                self.session.rep_hold_start = None
        else:
            self.session.rep_hold_start = None

        if rep_completed_now:
            status = "REPETICIÓN VÁLIDA"
            status_color = "#16a34a"
            message = "¡Excelente! Repetición válida. Regresa arriba."
            message_bg = "#166534"
        elif knee_deg <= REST_THRESHOLD_DEG:
            status = "LISTO"
            status_color = "#2563eb"
            message = "Prepárate y baja de forma controlada"
            message_bg = "#1e3a8a"
        elif too_low:
            status = "BAJA MÁS"
            status_color = "#f59e0b"
            message = "Baja un poco más para llegar al objetivo"
            message_bg = "#92400e"
        elif near_low:
            status = "CASI"
            status_color = "#f59e0b"
            message = "Vas bien, un poco más abajo"
            message_bg = "#78350f"
        elif too_high:
            status = "SUBE"
            status_color = "#ef4444"
            message = "Sube un poco, te pasaste de profundidad"
            message_bg = "#7f1d1d"
        elif near_high:
            status = "AJUSTA"
            status_color = "#f97316"
            message = "Un poco menos profundo y lo logras"
            message_bg = "#7c2d12"
        elif in_target and not emg_ok:
            status = "ACTIVA MÁS"
            status_color = "#eab308"
            message = "Ángulo correcto. Aprieta más el cuádriceps"
            message_bg = "#713f12"
        elif in_target and emg_ok:
            remaining = max(0.0, hold_seconds - held)
            status = "MANTÉN"
            status_color = "#22c55e"
            message = f"Perfecto. Mantén {remaining:.1f} s"
            message_bg = "#14532d"
        else:
            status = "MOVIMIENTO"
            status_color = "#64748b"
            message = "Muévete de forma controlada"
            message_bg = "#334155"

        self.last_game_status = status.replace(" ", "_")
        self.current_zone_color = status_color
        self.status_value_label.setText(status)
        self.status_value_label.setStyleSheet(f"color: {status_color};")

        goal_progress = int(min(100, (self.session.reps_completed / max(1, reps_goal)) * 100))
        self.goal_bar.setValue(goal_progress)
        self.hold_bar.setValue(hold_progress)
        self.score_value_label.setText(str(self.session.score))

        if status in ("REPETICIÓN VÁLIDA", "MANTÉN"):
            self.update_progress_color(self.knee_bar, "#22c55e")
            self.update_progress_color(self.hold_bar, "#22c55e")
        elif status in ("BAJA MÁS", "CASI", "ACTIVA MÁS", "AJUSTA"):
            self.update_progress_color(self.knee_bar, "#f59e0b")
            self.update_progress_color(self.hold_bar, "#eab308")
        else:
            self.update_progress_color(self.knee_bar, "#ef4444")
            self.update_progress_color(self.hold_bar, "#ef4444")

        if emg_pct >= emg_min:
            self.update_progress_color(self.emg_bar, "#22c55e")
        elif emg_pct >= max(1, emg_min - 8):
            self.update_progress_color(self.emg_bar, "#f59e0b")
        else:
            self.update_progress_color(self.emg_bar, "#a78bfa")

        if goal_progress >= 100:
            self.update_progress_color(self.goal_bar, "#22c55e")
        else:
            self.update_progress_color(self.goal_bar, status_color)

        self.session.last_sample_timestamp = t

        return {
            "message": message,
            "message_bg": message_bg,
            "knee_deg": knee_deg,
            "target_min": target_min,
            "target_max": target_max,
            "status_color": status_color,
            "status_text": status,
            "hold_progress": hold_progress,
            "goal_progress": goal_progress,
            "reps_completed": self.session.reps_completed,
            "reps_goal": reps_goal,
            "score": self.session.score,
            "emg_pct": emg_pct,
            "hold_seconds": hold_seconds,
        }

    def save_session_summary(self):
        if not self.session.samples:
            QMessageBox.warning(self, "Guardar", "No hay muestras para guardar.")
            return

        session_dt = self.session.start_datetime or datetime.now()
        stamp = session_dt.strftime("%Y%m%d_%H%M%S")
        patient_id = self.session.patient_id or "SIN_ID"
        safe_patient = "".join(c if c.isalnum() or c in "-_" else "_" for c in patient_id)

        samples_path = os.path.join(DATA_DIR, f"muestras_{safe_patient}_{stamp}.csv")
        summary_path = os.path.join(DATA_DIR, "resumen_sesiones.csv")

        with open(samples_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=["timestamp_s", "emg_raw", "emg_env", "emg_pct", "knee_deg", "status", "score"],
            )
            writer.writeheader()
            writer.writerows(self.session.samples)

        summary_exists = os.path.exists(summary_path)
        with open(summary_path, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            if not summary_exists:
                writer.writerow([
                    "fecha",
                    "id_paciente",
                    "nombre",
                    "terapeuta",
                    "notas",
                    "nivel",
                    "reps_completadas",
                    "meta_reps",
                    "angulo_max_deg",
                    "emg_max_pct",
                    "tiempo_en_zona_s",
                    "puntaje",
                    "archivo_muestras",
                ])
            writer.writerow([
                session_dt.isoformat(timespec="seconds"),
                self.session.patient_id,
                self.session.patient_name,
                self.therapist_input.text().strip(),
                self.notes_input.text().strip(),
                self.session.level_name,
                self.session.reps_completed,
                self.reps_goal_box.value(),
                round(self.session.angle_max, 2),
                round(self.session.emg_max, 2),
                round(self.session.good_zone_time, 2),
                self.session.score,
                os.path.basename(samples_path),
            ])

        QMessageBox.information(
            self,
            "Guardado",
            f"Resumen guardado correctamente.\n\nMuestras: {samples_path}\nResumen: {summary_path}",
        )

    def show_message(self, title, text):
        print(f"[{title}] {text}")


def main():
    pg.setConfigOptions(antialias=True)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_TITLE)
    window = MainWindow()
    window.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
