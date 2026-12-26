"""Interface visual desktop leve (Tkinter) para controlar o BotPulse."""

import asyncio
from dataclasses import replace
import logging
import os
import queue
import subprocess
import threading
import tkinter as tk
from tkinter import scrolledtext, ttk

from taskpulse.browser import DEFAULT_CDP_PORT, _find_browser_executable
from taskpulse.config import Settings, load_settings
from taskpulse.runner import run_loop, run_social_loop
from taskpulse.storage import TaskStorage


class _QueueLogHandler(logging.Handler):
    def __init__(self, log_queue: queue.Queue[str]) -> None:
        super().__init__()
        self.log_queue = log_queue

    def emit(self, record: logging.LogRecord) -> None:
        self.log_queue.put(self.format(record))


class BotPulseApp:
    """App visual com controles de ativação, tipos de tarefa e timer limite."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("BotPulse • TaskPulse")
        self.root.geometry("680x560")
        self.root.configure(bg="#0b0f17")
        self.root.minsize(600, 500)

        self.settings: Settings = load_settings()
        self.storage = TaskStorage(self.settings.db_path)

        self.log_queue: queue.Queue[str] = queue.Queue()
        self.worker_thread: threading.Thread | None = None
        self.stop_event: asyncio.Event | None = None
        self.worker_loop: asyncio.AbstractEventLoop | None = None
        self._closing = False

        self._setup_logging()
        self._build_ui()
        self._refresh_stats()
        self.root.after(200, self._drain_logs)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _setup_logging(self) -> None:
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%H:%M:%S")
        handler = _QueueLogHandler(self.log_queue)
        handler.setFormatter(fmt)

        root_logger = logging.getLogger()
        root_logger.setLevel(logging.INFO)
        root_logger.addHandler(handler)

        try:
            self.settings.data_dir.mkdir(parents=True, exist_ok=True)
            fh = logging.FileHandler(self.settings.data_dir / "botpulse.log", encoding="utf-8")
            fh.setFormatter(fmt)
            root_logger.addHandler(fh)
        except Exception:
            pass

    def _build_ui(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TCheckbutton", background="#131a26", foreground="#e5e7eb", font=("Segoe UI", 10))
        style.configure("TLabel", background="#131a26", foreground="#e5e7eb", font=("Segoe UI", 10))

        # Cabeçalho
        header = tk.Frame(self.root, bg="#131a26", highlightbackground="#1f293a", highlightthickness=1, padx=16, pady=12)
        header.pack(fill="x", padx=14, pady=(14, 8))

        title_box = tk.Frame(header, bg="#131a26")
        title_box.pack(side="left", fill="x", expand=True)
        tk.Label(title_box, text="BotPulse • TaskPulse", bg="#131a26", fg="#f9fafb", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        self.status_lbl = tk.Label(title_box, text="Status: Parado", bg="#131a26", fg="#9ca3af", font=("Segoe UI", 10))
        self.status_lbl.pack(anchor="w")

        self.toggle_btn = tk.Button(
            header,
            text="▶ Ativar",
            command=self.toggle_bot,
            bg="#22c55e",
            fg="#052e16",
            activebackground="#16a34a",
            font=("Segoe UI", 10, "bold"),
            relief="flat",
            padx=16,
            pady=8,
            cursor="hand2",
        )
        self.toggle_btn.pack(side="right", padx=(8, 0))

        self.browser_btn = tk.Button(
            header,
            text="🌐 Abrir Navegador",
            command=self.open_browser_for_login,
            bg="#1f293a",
            fg="#e5e7eb",
            activebackground="#374151",
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            padx=12,
            pady=8,
            cursor="hand2",
        )
        self.browser_btn.pack(side="right")

        # Abas: Sites/Visualizações e Tarefas Sociais (Extensão)
        style.configure("TNotebook", background="#0b0f17", borderwidth=0)
        style.configure("TNotebook.Tab", background="#1f293a", foreground="#9ca3af", padding=[14, 6], font=("Segoe UI", 9, "bold"))
        style.map("TNotebook.Tab", background=[("selected", "#131a26")], foreground=[("selected", "#38bdf8")])

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="x", padx=14, pady=6)

        # --- Aba 1: Sites / Visualizações ---
        opts = tk.Frame(self.notebook, bg="#131a26", highlightbackground="#1f293a", highlightthickness=1, padx=16, pady=12)
        self.notebook.add(opts, text="🌐 Sites / Visualizações")

        tk.Label(opts, text="Serviços ativos:", bg="#131a26", fg="#9ca3af", font=("Segoe UI", 9, "bold")).grid(row=0, column=0, sticky="w", pady=(0, 6))

        self.nav_var = tk.BooleanVar(value=self.settings.enable_navigation_tasks)
        self.yt_var = tk.BooleanVar(value=self.settings.enable_youtube_tasks)
        self.dry_var = tk.BooleanVar(value=False)
        self.fallback_social_var = tk.BooleanVar(value=True)

        ttk.Checkbutton(opts, text="Navegação (Sites)", variable=self.nav_var).grid(row=1, column=0, sticky="w", padx=(0, 18))
        ttk.Checkbutton(opts, text="Visualizações (YouTube)", variable=self.yt_var).grid(row=1, column=1, sticky="w", padx=(0, 18))
        ttk.Checkbutton(opts, text="Modo Simulação (não clica)", variable=self.dry_var).grid(row=1, column=2, sticky="w")
        ttk.Checkbutton(
            opts,
            text="Se acabar sites, pular para Tarefas Sociais selecionadas",
            variable=self.fallback_social_var,
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 0))

        # Timer e limites por hora/dia
        row2 = tk.Frame(opts, bg="#131a26")
        row2.grid(row=3, column=0, columnspan=3, sticky="w", pady=(10, 0))

        tk.Label(row2, text="Rodar (min, 0=contínuo):", bg="#131a26", fg="#e5e7eb", font=("Segoe UI", 9)).pack(side="left")
        self.minutes_var = tk.StringVar(value="0")
        tk.Entry(row2, textvariable=self.minutes_var, width=5, bg="#0b0f17", fg="#f9fafb", insertbackground="#f9fafb", relief="flat").pack(side="left", padx=(4, 12))

        tk.Label(row2, text="Máx./h:", bg="#131a26", fg="#e5e7eb", font=("Segoe UI", 9)).pack(side="left")
        self.max_hour_var = tk.StringVar(value=str(self.settings.max_tasks_per_hour))
        tk.Entry(row2, textvariable=self.max_hour_var, width=4, bg="#0b0f17", fg="#f9fafb", insertbackground="#f9fafb", relief="flat").pack(side="left", padx=(4, 10))

        tk.Label(row2, text="Máx./dia:", bg="#131a26", fg="#e5e7eb", font=("Segoe UI", 9)).pack(side="left")
        self.max_day_var = tk.StringVar(value="0")
        tk.Entry(row2, textvariable=self.max_day_var, width=5, bg="#0b0f17", fg="#f9fafb", insertbackground="#f9fafb", relief="flat").pack(side="left", padx=(4, 12))

        self.sites_unlimited_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(row2, text="Livre de limite", variable=self.sites_unlimited_var).pack(side="left")

        # --- Aba 2: Tarefas Sociais (Extensão) ---
        social_tab = tk.Frame(self.notebook, bg="#131a26", highlightbackground="#1f293a", highlightthickness=1, padx=16, pady=12)
        self.notebook.add(social_tab, text="🧩 Tarefas Sociais (Extensão)")

        tk.Label(
            social_tab,
            text="Ações sociais (requer extensão TaskPulse Task Verifier):",
            bg="#131a26",
            fg="#9ca3af",
            font=("Segoe UI", 9, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        self.ig_comments_var = tk.BooleanVar(value=True)
        self.ig_followers_var = tk.BooleanVar(value=True)
        self.ig_likes_var = tk.BooleanVar(value=True)
        self.le_likes_var = tk.BooleanVar(value=True)
        self.social_dry_var = tk.BooleanVar(value=False)

        checks_grid = tk.Frame(social_tab, bg="#131a26")
        checks_grid.pack(fill="x", anchor="w")

        # Coluna 1: Instagram
        tk.Label(checks_grid, text="Instagram", bg="#131a26", fg="#38bdf8", font=("Segoe UI", 8, "bold")).grid(row=0, column=0, sticky="w", padx=(0, 28))
        ttk.Checkbutton(checks_grid, text="Comentários", variable=self.ig_comments_var).grid(row=1, column=0, sticky="w", padx=(0, 28))
        ttk.Checkbutton(checks_grid, text="Seguidores", variable=self.ig_followers_var).grid(row=2, column=0, sticky="w", padx=(0, 28))
        ttk.Checkbutton(checks_grid, text="Curtidas", variable=self.ig_likes_var).grid(row=3, column=0, sticky="w", padx=(0, 28))

        # Coluna 2: LinkedIn
        tk.Label(checks_grid, text="LinkedIn", bg="#131a26", fg="#38bdf8", font=("Segoe UI", 8, "bold")).grid(row=0, column=1, sticky="w", padx=(0, 28))
        ttk.Checkbutton(checks_grid, text="Curtidas (le-likes)", variable=self.le_likes_var).grid(row=1, column=1, sticky="w", padx=(0, 28))

        # Coluna 3: Opções
        tk.Label(checks_grid, text="Opções", bg="#131a26", fg="#9ca3af", font=("Segoe UI", 8, "bold")).grid(row=0, column=2, sticky="w")
        ttk.Checkbutton(checks_grid, text="Modo Simulação", variable=self.social_dry_var).grid(row=1, column=2, sticky="w")

        tk.Label(
            social_tab,
            text="Fila automática: após 5 pulos/erros seguidos ou fim da lista, avisa no Telegram e muda para a próxima.",
            bg="#131a26",
            fg="#6b7280",
            font=("Segoe UI", 8),
        ).pack(anchor="w", pady=(8, 0))

        srow2 = tk.Frame(social_tab, bg="#131a26")
        srow2.pack(fill="x", anchor="w", pady=(8, 0))

        tk.Label(srow2, text="Rodar (min, 0=contínuo):", bg="#131a26", fg="#e5e7eb", font=("Segoe UI", 9)).pack(side="left")
        self.social_minutes_var = tk.StringVar(value="0")
        tk.Entry(srow2, textvariable=self.social_minutes_var, width=5, bg="#0b0f17", fg="#f9fafb", insertbackground="#f9fafb", relief="flat").pack(side="left", padx=(4, 12))

        tk.Label(srow2, text="Máx./h:", bg="#131a26", fg="#e5e7eb", font=("Segoe UI", 9)).pack(side="left")
        self.social_max_hour_var = tk.StringVar(value="10")
        tk.Entry(srow2, textvariable=self.social_max_hour_var, width=4, bg="#0b0f17", fg="#f9fafb", insertbackground="#f9fafb", relief="flat").pack(side="left", padx=(4, 10))

        tk.Label(srow2, text="Máx./dia:", bg="#131a26", fg="#e5e7eb", font=("Segoe UI", 9)).pack(side="left")
        self.social_max_day_var = tk.StringVar(value="0")
        tk.Entry(srow2, textvariable=self.social_max_day_var, width=5, bg="#0b0f17", fg="#f9fafb", insertbackground="#f9fafb", relief="flat").pack(side="left", padx=(4, 12))

        self.social_unlimited_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(srow2, text="Livre de limite", variable=self.social_unlimited_var).pack(side="left")

        # Resumo de ganhos
        stats = tk.Frame(self.root, bg="#131a26", highlightbackground="#1f293a", highlightthickness=1, padx=16, pady=10)
        stats.pack(fill="x", padx=14, pady=6)
        self.stats_lbl = tk.Label(stats, text="Hoje: 0 tarefas ($0.0000)   |   Total geral: 0 tarefas ($0.0000)", bg="#131a26", fg="#38bdf8", font=("Segoe UI", 10, "bold"))
        self.stats_lbl.pack(anchor="w")

        # Logs
        log_frame = tk.Frame(self.root, bg="#131a26", highlightbackground="#1f293a", highlightthickness=1, padx=10, pady=10)
        log_frame.pack(fill="both", expand=True, padx=14, pady=(6, 14))

        log_header = tk.Frame(log_frame, bg="#131a26")
        log_header.pack(fill="x", pady=(0, 6))
        tk.Label(log_header, text="Logs & Diagnóstico", bg="#131a26", fg="#9ca3af", font=("Segoe UI", 9, "bold")).pack(side="left")

        tk.Button(
            log_header,
            text="📋 Copiar Logs",
            command=self.copy_logs,
            bg="#0284c7",
            fg="#ffffff",
            activebackground="#0369a1",
            font=("Segoe UI", 8, "bold"),
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="right", padx=(6, 0))

        tk.Button(
            log_header,
            text="🧹 Limpar",
            command=self.clear_logs,
            bg="#1f293a",
            fg="#e5e7eb",
            activebackground="#374151",
            font=("Segoe UI", 8),
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="right", padx=(6, 0))

        tk.Button(
            log_header,
            text="🔍 Inspecionar Página",
            command=self.inspect_page,
            bg="#7c3aed",
            fg="#ffffff",
            activebackground="#6d28d9",
            font=("Segoe UI", 8, "bold"),
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
        ).pack(side="right")

        self.log_box = scrolledtext.ScrolledText(
            log_frame,
            bg="#0b0f17",
            fg="#d1d5db",
            font=("Consolas", 9),
            relief="flat",
            state="disabled",
            wrap="word",
        )
        self.log_box.pack(fill="both", expand=True)

    def open_browser_for_login(self) -> None:
        exe = _find_browser_executable(self.settings.browser_executable_path or None)
        if not exe:
            logging.warning("Chromium/Chrome não encontrado no sistema.")
            return
        self.settings.browser_profile_dir.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(
            [
                exe,
                f"--remote-debugging-port={DEFAULT_CDP_PORT}",
                f"--user-data-dir={self.settings.browser_profile_dir.resolve()}",
                self.settings.hub_url,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        logging.info("Navegador aberto na porta %d. Faça login se precisar e depois clique em Ativar.", DEFAULT_CDP_PORT)

    def toggle_bot(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            self._stop_bot()
        else:
            self._start_bot()

    def _start_bot(self) -> None:
        current_tab = self.notebook.index(self.notebook.select())

        if current_tab == 1:
            # Aba 2: Tarefas Sociais (Extensão)
            try:
                minutes = max(0, int(self.social_minutes_var.get().strip() or "0"))
                if self.social_unlimited_var.get():
                    max_hour = 0
                    max_day = 0
                else:
                    max_hour = max(0, int(self.social_max_hour_var.get().strip() or "0"))
                    max_day = max(0, int(self.social_max_day_var.get().strip() or "0"))
            except ValueError:
                logging.error("Informe números válidos em minutos e limites (Social).")
                return

            run_settings = replace(
                load_settings(),
                dry_run=self.social_dry_var.get(),
                max_tasks_per_day=max_day,
                headless=False,
            )
            enable_ig_comments = self.ig_comments_var.get()
            enable_ig_followers = self.ig_followers_var.get()
            enable_ig_likes = self.ig_likes_var.get()
            enable_le_likes = self.le_likes_var.get()

            self.toggle_btn.config(text="⏹ Parar", bg="#ef4444", fg="#ffffff", activebackground="#dc2626")
            self.status_lbl.config(text="Status: Rodando (Tarefas Sociais)...", fg="#22c55e")

            def _social_runner() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self.worker_loop = loop
                self.stop_event = asyncio.Event()
                try:
                    loop.run_until_complete(
                        run_social_loop(
                            run_settings,
                            enable_ig_comments=enable_ig_comments,
                            enable_ig_followers=enable_ig_followers,
                            enable_ig_likes=enable_ig_likes,
                            enable_le_likes=enable_le_likes,
                            max_per_hour=max_hour,
                            max_runtime_minutes=minutes,
                            stop_event=self.stop_event,
                        )
                    )
                finally:
                    loop.close()
                    self.root.after(0, self._on_worker_finished)

            self.worker_thread = threading.Thread(target=_social_runner, daemon=True)
            self.worker_thread.start()
            return

        # Aba 1: Sites / Visualizações
        try:
            minutes = max(0, int(self.minutes_var.get().strip() or "0"))
            if self.sites_unlimited_var.get():
                max_hour = 0
                max_day = 0
            else:
                max_hour = max(0, int(self.max_hour_var.get().strip() or "0"))
                max_day = max(0, int(self.max_day_var.get().strip() or "0"))
        except ValueError:
            logging.error("Informe números válidos em minutos e limites.")
            return

        run_settings = replace(
            load_settings(),
            enable_navigation_tasks=self.nav_var.get(),
            enable_youtube_tasks=self.yt_var.get(),
            dry_run=self.dry_var.get(),
            max_tasks_per_hour=max_hour,
            max_tasks_per_day=max_day,
            headless=False,
        )

        fallback_queue: list[str] = []
        social_max_hour = 10
        if self.fallback_social_var.get():
            if self.ig_comments_var.get():
                fallback_queue.append("ig_comments")
            if self.ig_followers_var.get():
                fallback_queue.append("ig_followers")
            if self.ig_likes_var.get():
                fallback_queue.append("ig_likes")
            if self.le_likes_var.get():
                fallback_queue.append("le_likes")
            if self.social_unlimited_var.get():
                social_max_hour = 0
            else:
                try:
                    social_max_hour = max(0, int(self.social_max_hour_var.get().strip() or "0"))
                except ValueError:
                    social_max_hour = 0

        self.toggle_btn.config(text="⏹ Parar", bg="#ef4444", fg="#ffffff", activebackground="#dc2626")
        self.status_lbl.config(text="Status: Rodando (Sites/Visualizações)...", fg="#22c55e")

        def _runner() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self.worker_loop = loop
            self.stop_event = asyncio.Event()
            try:
                loop.run_until_complete(
                    run_loop(
                        run_settings,
                        max_runtime_minutes=minutes,
                        stop_event=self.stop_event,
                        fallback_social_queue=fallback_queue,
                        social_max_per_hour=social_max_hour,
                    )
                )
            finally:
                loop.close()
                self.root.after(0, self._on_worker_finished)

        self.worker_thread = threading.Thread(target=_runner, daemon=True)
        self.worker_thread.start()

    def _stop_bot(self) -> None:
        self.status_lbl.config(text="Status: Parando...", fg="#f59e0b")
        if (
            self.worker_thread
            and self.worker_thread.is_alive()
            and self.worker_loop
            and not self.worker_loop.is_closed()
            and self.stop_event
        ):
            try:
                self.worker_loop.call_soon_threadsafe(self.stop_event.set)
            except RuntimeError:
                pass
        elif not self._closing:
            self._on_worker_finished()

    def _on_worker_finished(self) -> None:
        if self._closing:
            return
        self.toggle_btn.config(text="▶ Ativar", bg="#22c55e", fg="#052e16", activebackground="#16a34a")
        self.status_lbl.config(text="Status: Parado", fg="#9ca3af")
        self._refresh_stats()

    def _refresh_stats(self) -> None:
        if self._closing:
            return
        s = self.storage.get_summary()
        self.stats_lbl.config(
            text=f"Hoje: {s['today_count']} tarefas (${s['today_usd']:.4f})   |   Total geral: {s['total_count']} tarefas (${s['total_usd']:.4f})"
        )
        self.root.after(5000, self._refresh_stats)

    def _drain_logs(self) -> None:
        if self._closing:
            return
        while not self.log_queue.empty():
            line = self.log_queue.get_nowait()
            self.log_box.config(state="normal")
            self.log_box.insert("end", line + "\n")
            self.log_box.see("end")
            self.log_box.config(state="disabled")
        self.root.after(200, self._drain_logs)

    def copy_logs(self) -> None:
        text = self.log_box.get("1.0", "end-1c")
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update()
        self.status_lbl.config(text="Status: Logs copiados! Cole no chat.", fg="#38bdf8")

    def clear_logs(self) -> None:
        self.log_box.config(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.config(state="disabled")

    def inspect_page(self) -> None:
        """Espião: lê a URL, título, tabelas e botões reais da aba aberta via CDP."""
        def _run_inspect() -> None:
            from taskpulse.browser import open_persistent_browser

            async def _do_inspect() -> None:
                s = load_settings()
                async with open_persistent_browser(
                    profile_dir=s.browser_profile_dir,
                    headless=False,
                    executable_path=s.browser_executable_path or None,
                ) as ctx:
                    logging.info("=== ESPIÃO: %d aba(s) aberta(s) ===", len(ctx.pages))
                    for i, p in enumerate(ctx.pages):
                        try:
                            title = await p.title()
                        except Exception:
                            title = "?"
                        logging.info("Aba %d: url=%s | title=%s", i, p.url, title)

                    page = next(
                        (p for p in ctx.pages if "taskpul.se" in (p.url or "").lower()),
                        ctx.pages[0] if ctx.pages else None,
                    )
                    if not page:
                        logging.warning("ESPIÃO: nenhuma aba encontrada.")
                        return

                    info = await page.evaluate(
                        """() => {
                            const tables = document.querySelectorAll('table').length;
                            const tbodyTr = document.querySelectorAll('table tbody tr').length;
                            const allTr = document.querySelectorAll('tr').length;
                            const buttons = Array.from(document.querySelectorAll('button, a'))
                                .map(el => ({
                                    tag: el.tagName,
                                    text: (el.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 40),
                                    href: el.getAttribute('href') || ''
                                }))
                                .filter(x => x.text.toLowerCase().includes('iniciar') || x.text.toLowerCase().includes('start') || x.href.includes('surfing'))
                                .slice(0, 12);
                            const bodySample = (document.body ? document.body.innerText : '').replace(/\\s+/g, ' ').slice(0, 300);
                            return { url: location.href, title: document.title, tables, tbodyTr, allTr, buttons, bodySample };
                        }"""
                    )
                    logging.info("ESPIÃO URL: %s", info["url"])
                    logging.info("ESPIÃO TITLE: %s", info["title"])
                    logging.info(
                        "ESPIÃO DOM: tables=%s | tbody_tr=%s | all_tr=%s",
                        info["tables"], info["tbodyTr"], info["allTr"],
                    )
                    logging.info("ESPIÃO BOTÕES/LINKS 'Iniciar/surfing': %s", info["buttons"])
                    logging.info("ESPIÃO TEXTO (início): %s", info["bodySample"])

            try:
                asyncio.run(_do_inspect())
            except Exception as exc:
                logging.exception("ESPIÃO ERRO: %s", exc)

        threading.Thread(target=_run_inspect, daemon=True).start()

    def _on_close(self) -> None:
        self._closing = True
        self._stop_bot()
        try:
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass
        os._exit(0)


def launch_app() -> None:
    root = tk.Tk()
    BotPulseApp(root)
    root.mainloop()
