"""Atualização automática (live update) do LiveView a partir das releases do GitHub.

Suporta todas as formas de distribuição do app:

- **Windows** instalado (Inno Setup): baixa o instalador mais recente, executa em modo
  silencioso depois que o processo atual fechar e abre a nova versão sozinho.
- **Windows portátil** (`.zip`): baixa e extrai a nova pasta para um diretório temporário;
  um script PowerShell aguarda o app fechar, troca a pasta e inicia o novo executável.
- **macOS ARM64** (`.app` / `.dmg`): baixa o DMG, copia o novo `.app` para um diretório
  temporário e um script troca o app depois que o processo atual sair, abrindo-o em seguida.
- **Linux AppImage**: baixa o novo AppImage, substitui o arquivo em uso de forma atômica e
  relança o novo AppImage.
- **Linux Arch (pacote do sistema)**: baixa o `.pkg.tar.zst` e instala com `pkexec pacman -U`
  (com fallback para `sudo -n`), depois relança o LiveView.
- **Código-fonte / ambiente virtual / instalação Python**: baixa o código da tag no GitHub,
  atualiza o pacote `liveview` instalado e relança com a nova versão.

A verificação e o download são feitos em segundo plano pela interface; este módulo não
depende do Qt para poder ser testado isoladamente.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import requests

from . import __version__
from . import config
from . import platform_support as ps

GITHUB_REPO = "Marcio2AA/liveview"
GITHUB_API = f"https://api.github.com/repos/{GITHUB_REPO}"
RELEASES_LATEST_URL = f"{GITHUB_API}/releases/latest"
RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases"

ProgressFn = Callable[[int, str], None]


class UpdateError(RuntimeError):
    """Falha amigável durante a verificação, download ou instalação da atualização."""


@dataclass
class ReleaseInfo:
    version: str
    tag: str
    title: str = ""
    notes: str = ""
    html_url: str = ""
    assets: dict[str, str] = field(default_factory=dict)
    published_at: str = ""

    def asset_url(self, name: str) -> str:
        return self.assets.get(name, "")


@dataclass
class PreparedUpdate:
    """Atualização baixada/preparada; `launch()` inicia a troca/reinício."""

    version: str
    kind: str
    launch: Callable[[], None]
    artifact: str = ""


# ---------------------------------------------------------------------------
# Versões e release do GitHub
# ---------------------------------------------------------------------------

def _version_tuple(value: str) -> tuple[int, ...]:
    raw = (value or "").strip().lstrip("vV")
    # ignora sufixos de pré-lançamento/metadados (ex.: 1.2.3-beta.1)
    raw = re.split(r"[-+]", raw, maxsplit=1)[0]
    parts: list[int] = []
    for piece in raw.split("."):
        m = re.match(r"\d+", piece)
        if not m:
            break
        parts.append(int(m.group(0)))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def is_newer(latest: str, current: str = __version__) -> bool:
    """True se a versão `latest` for mais nova que `current`."""
    return _version_tuple(latest) > _version_tuple(current)


def _github_api_base() -> str:
    """Base da API de releases (sobrescrevível para testes de integração)."""
    return (os.environ.get("LIVEVIEW_GITHUB_API") or GITHUB_API).rstrip("/")


def fetch_latest_release(timeout: float = 12.0) -> ReleaseInfo:
    """Consulta a release mais recente publicada no GitHub."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"LiveView/{__version__}",
    }
    token = os.environ.get("LIVEVIEW_GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"{_github_api_base()}/releases/latest"
    try:
        resp = requests.get(url, headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        raise UpdateError(f"Não foi possível consultar o GitHub: {exc}") from exc
    if resp.status_code == 404:
        raise UpdateError("Nenhuma versão publicada encontrada no GitHub.")
    if resp.status_code == 403:
        raise UpdateError("O GitHub limitou as consultas de atualização. Tente novamente mais tarde.")
    if resp.status_code >= 400:
        raise UpdateError(f"O GitHub respondeu com erro HTTP {resp.status_code}.")
    try:
        data = resp.json()
    except ValueError as exc:
        raise UpdateError("Resposta inválida do GitHub.") from exc
    if not isinstance(data, dict):
        raise UpdateError("Resposta inválida do GitHub.")
    tag = str(data.get("tag_name") or "").strip()
    version = str(data.get("name") or "").strip() or tag
    # Prefere a versão numérica do nome ("LiveView 0.9.0") ou da tag ("v0.9.0")
    m = re.search(r"(\d+(?:\.\d+)+)", version) or re.search(r"(\d+(?:\.\d+)+)", tag)
    if m:
        version = m.group(1)
    elif tag:
        version = tag.lstrip("vV")
    if not tag and not version:
        raise UpdateError("A release mais recente do GitHub não tem versão.")
    assets: dict[str, str] = {}
    for item in data.get("assets") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        url = str(item.get("browser_download_url") or "")
        if name and url:
            assets[name] = url
    return ReleaseInfo(
        version=version,
        tag=tag or f"v{version}",
        title=str(data.get("name") or ""),
        notes=str(data.get("body") or ""),
        html_url=str(data.get("html_url") or RELEASES_PAGE),
        assets=assets,
        published_at=str(data.get("published_at") or ""),
    )


def check_for_update(current: str = __version__, timeout: float = 12.0) -> ReleaseInfo | None:
    """Retorna a release mais recente se houver versão nova; caso contrário None."""
    release = fetch_latest_release(timeout=timeout)
    if not is_newer(release.version, current):
        return None
    return release


# ---------------------------------------------------------------------------
# Detecção da forma de instalação e escolha do arquivo certo
# ---------------------------------------------------------------------------

def _app_bundle_path() -> Path | None:
    exe = Path(sys.executable).resolve()
    for parent in exe.parents:
        if parent.suffix.lower() == ".app":
            return parent
    return None


def detect_install_kind() -> str:
    """Identifica como o LiveView está sendo executado."""
    appimage = (os.environ.get("LIVEVIEW_APPIMAGE") or os.environ.get("APPIMAGE") or "").strip()
    if appimage and Path(appimage).is_file():
        return "appimage"
    if ps.IS_WINDOWS:
        if ps.is_frozen():
            exe_dir = Path(sys.executable).resolve().parent
            try:
                # O Inno Setup numera o desinstalador (unins000.exe, unins001.exe,
                # unins002.exe...) conforme a quantidade de instalações na pasta.
                if any(p.is_file() for p in exe_dir.glob("unins*.exe")):
                    return "windows-installed"
            except OSError:
                pass
            return "windows-portable"
        return "source"
    if ps.IS_MACOS:
        if ps.is_frozen() and _app_bundle_path() is not None:
            return "macos-app"
        return "source"
    # Linux sem AppImage
    try:
        pkg_dir = Path(__file__).resolve().parent
        if str(pkg_dir).startswith("/usr/"):
            return "arch-package"
    except OSError:
        pass
    return "source"


def select_asset(release: ReleaseInfo, kind: str) -> tuple[str, str]:
    """Retorna (nome_do_arquivo, url) adequado ao tipo de instalação."""
    if kind == "source":
        tag = release.tag or f"v{release.version}"
        name = f"liveview-{release.version}-source.tar.gz"
        url = f"https://github.com/{GITHUB_REPO}/archive/refs/tags/{tag}.tar.gz"
        return name, url

    def pick(pattern: str) -> tuple[str, str]:
        rx = re.compile(pattern)
        # prefere a versão exata; se não houver, aceita qualquer asset que combine
        matches = [(name, url) for name, url in release.assets.items() if rx.search(name)]
        if not matches:
            raise UpdateError(
                f"A versão {release.version} não publicou o pacote necessário para esta instalação ({pattern})."
            )
        ver = release.version.replace(".", r"\.")
        matches.sort(key=lambda item: (0 if re.search(ver, item[0]) else 1, item[0]))
        return matches[0]

    if kind == "appimage":
        return pick(r"^LiveView-.*-x86_64\.AppImage$")
    if kind == "windows-installed":
        return pick(r"^LiveView-Setup-.*-x64\.exe$")
    if kind == "windows-portable":
        return pick(r"^LiveView-.*-windows-x64-portable\.zip$")
    if kind == "macos-app":
        return pick(r"^LiveView-.*-macos-arm64\.dmg$")
    if kind == "arch-package":
        return pick(r"^liveview-.*-any\.pkg\.tar\.zst$")
    raise UpdateError(f"Tipo de instalação desconhecido: {kind}")


# ---------------------------------------------------------------------------
# Download com progresso e verificação SHA-256
# ---------------------------------------------------------------------------

def _emit(progress: ProgressFn | None, pct: int, message: str) -> None:
    if progress is None:
        return
    try:
        progress(max(0, min(100, int(pct))), str(message))
    except Exception:  # noqa: BLE001
        pass


def _expected_sha256(release: ReleaseInfo, asset_name: str) -> str:
    """Lê SHA256SUMS.txt da release (se existir) e retorna o hash do arquivo."""
    url = release.assets.get("SHA256SUMS.txt", "")
    if not url:
        return ""
    try:
        resp = requests.get(url, timeout=12, headers={"User-Agent": f"LiveView/{__version__}"})
        if resp.status_code != 200:
            return ""
        for line in resp.text.splitlines():
            bits = line.split()
            if len(bits) >= 2 and bits[-1].lstrip("*") == asset_name:
                digest = bits[0].strip().lower()
                if re.fullmatch(r"[0-9a-f]{64}", digest):
                    return digest
    except Exception:  # noqa: BLE001
        return ""
    return ""


def _sha256_file(path: Path) -> str:
    import hashlib

    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 256)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def download_file(url: str, dest: Path, *, progress: ProgressFn | None = None,
                  expected_sha256: str = "", start_pct: int = 0, end_pct: int = 78,
                  label: str = "Baixando atualização") -> Path:
    """Baixa `url` para `dest` mostrando o progresso e opcionalmente confere o SHA-256."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    try:
        with requests.get(url, stream=True, timeout=(15, 120),
                          headers={"User-Agent": f"LiveView/{__version__}"}) as resp:
            if resp.status_code >= 400:
                raise UpdateError(f"Falha ao baixar a atualização (HTTP {resp.status_code}).")
            total = 0
            try:
                total = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                total = 0
            done = 0
            last_pct = -1
            with tmp.open("wb") as fh:
                for chunk in resp.iter_content(chunk_size=1024 * 128):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    done += len(chunk)
                    if total > 0:
                        frac = min(1.0, done / total)
                        pct = int(start_pct + frac * (end_pct - start_pct))
                        if pct != last_pct:
                            last_pct = pct
                            _emit(progress, pct, f"{label}… {int(frac * 100)}%")
                    else:
                        mb = done / (1024 * 1024)
                        _emit(progress, start_pct, f"{label}… {mb:.1f} MB")
        if expected_sha256:
            _emit(progress, end_pct, "Verificando integridade do arquivo…")
            got = _sha256_file(tmp)
            if got.lower() != expected_sha256.lower():
                raise UpdateError("O arquivo baixado está corrompido (SHA-256 não confere). Tente novamente.")
        tmp.replace(dest)
        return dest
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


# ---------------------------------------------------------------------------
# Instalação por plataforma
# ---------------------------------------------------------------------------

def _detached_kwargs() -> dict:
    """Parâmetros para iniciar um processo desacoplado do app atual."""
    if ps.IS_WINDOWS:
        # DETACHED_PROCESS é incompatível com CREATE_NO_WINDOW e, em apps GUI
        # (sem console), deixar os handles padrão herdados pode falhar com
        # WinError 6; usamos CREATE_NO_WINDOW + NEW_GROUP e stdio em DEVNULL.
        flags = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        return {
            "creationflags": flags,
            "close_fds": True,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
    return {
        "start_new_session": True,
        "close_fds": True,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _sh_quote(value: str) -> str:
    return "'" + str(value).replace("'", "'\\''") + "'"


def _relaunch_current_command() -> list[str]:
    """Comando para abrir o próprio LiveView de novo (usado após atualizar)."""
    args = list(sys.argv[1:])
    if ps.is_frozen():
        return [sys.executable, *args]
    appimage = (os.environ.get("LIVEVIEW_APPIMAGE") or os.environ.get("APPIMAGE") or "").strip()
    if appimage and Path(appimage).is_file():
        return [appimage, *args]
    return [sys.executable, "-m", "liveview", *args]


def _in_new_interface() -> bool:
    return "--nova-interface" in sys.argv[1:]


def relaunch_with_new_interface() -> None:
    """Abre o LiveView de novo, na interface nova (a janela atual já deve ter sido fechada)."""
    command = [arg for arg in _relaunch_current_command() if arg != "--nova-interface"]
    _spawn_now([*command, "--nova-interface"])


def _spawn_now(command: list[str]) -> None:
    try:
        subprocess.Popen(command, **_detached_kwargs())
    except OSError as exc:
        raise UpdateError(f"Não foi possível iniciar a nova versão: {exc}") from exc


def _current_pid() -> int:
    return int(os.getpid())


def _update_log_path(work: Path) -> str:
    """Arquivo de log das atualizações (fora da pasta temporária removida)."""
    try:
        return str(update_cache_dir() / "update.log")
    except Exception:  # noqa: BLE001
        return str(work / "update.log")


def _write_powershell_script(path: Path, content: str) -> None:
    # UTF-8 com BOM: o Windows PowerShell 5.1 lê scripts sem BOM na página de
    # código ANSI e corrompe caminhos com acentos (ex.: usuário "João").
    path.write_text(content, encoding="utf-8-sig", newline="\r\n")


def _windows_script_header(log_path: str) -> list[str]:
    return [
        "$ErrorActionPreference = 'Stop'",
        f"$logPath = {_ps_quote(log_path)}",
        "try { New-Item -ItemType Directory -Force -Path (Split-Path -Parent $logPath) | Out-Null } catch {}",
        "function Write-Log([string]$Message) {",
        "  try {",
        "    $line = '[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message",
        "    Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8",
        "  } catch {}",
        "}",
        "function Wait-OldProcess([int]$OldPid, [int]$TimeoutSeconds = 90) {",
        "  $deadline = (Get-Date).AddSeconds($TimeoutSeconds)",
        "  while ((Get-Date) -lt $deadline) {",
        "    if ($null -eq (Get-Process -Id $OldPid -ErrorAction SilentlyContinue)) { return $true }",
        "    Start-Sleep -Milliseconds 250",
        "  }",
        "  try {",
        "    Write-Log ('Processo antigo {0} ainda ativo após {1}s; encerrando...' -f $OldPid, $TimeoutSeconds)",
        "    Stop-Process -Id $OldPid -Force -ErrorAction Stop",
        "  } catch {}",
        "  Start-Sleep -Milliseconds 800",
        "  return ($null -eq (Get-Process -Id $OldPid -ErrorAction SilentlyContinue))",
        "}",
    ]


def _reopen_same_interface(script: str) -> str:
    """Quem atualizou pela interface nova volta para ela quando o script do Windows reabre o app."""
    if not _in_new_interface():
        return script
    return script.replace("Start-Process -FilePath $exe ", "Start-Process -FilePath $exe -ArgumentList '--nova-interface' ")


def _build_windows_installed_script(pid: int, setup: Path, exe: Path, work: Path,
                                    log_path: str, version: str) -> str:
    install_dir = str(exe.parent)
    lines = _windows_script_header(log_path)
    lines += [
        f"$setup = {_ps_quote(str(setup))}",
        f"$exe = {_ps_quote(str(exe))}",
        f"$work = {_ps_quote(str(work))}",
        "try {",
        "  Set-Location -LiteralPath $env:TEMP",
        "  [Environment]::CurrentDirectory = $env:TEMP",
        f"  Write-Log {_ps_quote(f'=== Atualização instalada para v{version} (PID {pid}) ===')}",
        f"  [void](Wait-OldProcess -OldPid {pid})",
        "  Start-Sleep -Milliseconds 600",
        "  if (-not (Test-Path -LiteralPath $setup)) { throw \"Instalador não encontrado: $setup\" }",
        "  Write-Log 'Executando instalador em modo silencioso...'",
        "  $proc = Start-Process -FilePath $setup "
        f"-ArgumentList '/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART','/CLOSEAPPLICATIONS','/SP-',"
        f"{_ps_quote('/DIR=' + chr(34) + install_dir + chr(34))} "
        "-PassThru -Wait",
        "  $code = if ($null -ne $proc) { $proc.ExitCode } else { -1 }",
        "  Write-Log (\"Instalador finalizado com código $code.\")",
        "  if ($code -ne 0) { throw \"Instalador retornou código $code.\" }",
        "  if (-not (Test-Path -LiteralPath $exe)) { throw \"Executável não encontrado após a instalação: $exe\" }",
        "  Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe) | Out-Null",
        "  Write-Log 'Nova versão iniciada.'",
        "  Start-Sleep -Milliseconds 500",
        "  Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue",
        "  Write-Log 'Atualização concluída.'",
        "} catch {",
        "  Write-Log ('Falha na atualização: ' + $_.Exception.Message)",
        "  if (Test-Path -LiteralPath $exe) {",
        "    try {",
        "      Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe) | Out-Null",
        "      Write-Log 'Versão anterior relançada.'",
        "    } catch {",
        "      Write-Log ('Falha ao relançar a versão anterior: ' + $_.Exception.Message)",
        "    }",
        "  }",
        "  exit 1",
        "}",
    ]
    return _reopen_same_interface("\n".join(lines) + "\n")


def _build_windows_portable_script(pid: int, old_dir: Path, new_dir: Path, work: Path,
                                   log_path: str, version: str) -> str:
    lines = _windows_script_header(log_path)
    lines += [
        f"$old = {_ps_quote(str(old_dir))}",
        f"$new = {_ps_quote(str(new_dir))}",
        f"$work = {_ps_quote(str(work))}",
        "$exe = Join-Path $old 'LiveView.exe'",
        "$backup = $old + '.old-' + $PID",
        "$renamed = $false",
        "try {",
        "  Set-Location -LiteralPath $env:TEMP",
        "  [Environment]::CurrentDirectory = $env:TEMP",
        f"  Write-Log {_ps_quote(f'=== Atualização portátil para v{version} (PID {pid}) ===')}",
        f"  [void](Wait-OldProcess -OldPid {pid})",
        "  Start-Sleep -Milliseconds 600",
        "  if (-not (Test-Path -LiteralPath (Join-Path $new 'LiveView.exe'))) { throw \"Pacote extraído inválido: $new\" }",
        "  if (Test-Path -LiteralPath $old) {",
        "    for ($i = 0; $i -lt 60; $i++) {",
        "      try {",
        "        Rename-Item -LiteralPath $old -NewName (Split-Path -Leaf $backup) -ErrorAction Stop",
        "        $renamed = $true",
        "        break",
        "      } catch {",
        "        Start-Sleep -Milliseconds 500",
        "      }",
        "    }",
        "  }",
        "  if (Test-Path -LiteralPath $old) { throw \"Não foi possível liberar a pasta antiga: $old\" }",
        "  if ($renamed) { Write-Log \"Pasta antiga movida para $backup\" }",
        "  try {",
        "    Move-Item -LiteralPath $new -Destination $old -ErrorAction Stop",
        "  } catch {",
        "    Write-Log ('Move-Item falhou (' + $_.Exception.Message + '); copiando a nova pasta...')",
        "    if (Test-Path -LiteralPath $old) { Remove-Item -LiteralPath $old -Recurse -Force -ErrorAction SilentlyContinue }",
        "    New-Item -ItemType Directory -Force -Path $old | Out-Null",
        "    Get-ChildItem -LiteralPath $new -Force | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $old -Recurse -Force -ErrorAction Stop }",
        "    Remove-Item -LiteralPath $new -Recurse -Force -ErrorAction SilentlyContinue",
        "  }",
        "  if (-not (Test-Path -LiteralPath $exe)) { throw \"A nova pasta não contém LiveView.exe: $old\" }",
        "  if ($renamed) { Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue }",
        "  Start-Process -FilePath $exe -WorkingDirectory $old | Out-Null",
        "  Write-Log 'Nova versão iniciada.'",
        "  Start-Sleep -Milliseconds 500",
        "  Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue",
        "  Write-Log 'Atualização concluída.'",
        "} catch {",
        "  Write-Log ('Falha na atualização: ' + $_.Exception.Message)",
        "  if (-not (Test-Path -LiteralPath $exe)) {",
        "    if ($renamed -and (Test-Path -LiteralPath $backup)) {",
        "      if (Test-Path -LiteralPath $old) { Remove-Item -LiteralPath $old -Recurse -Force -ErrorAction SilentlyContinue }",
        "      try {",
        "        Rename-Item -LiteralPath $backup -NewName (Split-Path -Leaf $old) -ErrorAction Stop",
        "      } catch {",
        "        try {",
        "          if (Test-Path -LiteralPath $old) { Remove-Item -LiteralPath $old -Recurse -Force -ErrorAction SilentlyContinue }",
        "          New-Item -ItemType Directory -Force -Path $old | Out-Null",
        "          Get-ChildItem -LiteralPath $backup -Force | ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination $old -Recurse -Force -ErrorAction Stop }",
        "        } catch {",
        "          Write-Log ('Rollback falhou: ' + $_.Exception.Message)",
        "        }",
        "      }",
        "    }",
        "  }",
        "  if (Test-Path -LiteralPath $exe) {",
        "    try {",
        "      Start-Process -FilePath $exe -WorkingDirectory $old | Out-Null",
        "      Write-Log 'Versão anterior relançada.'",
        "    } catch {",
        "      Write-Log ('Falha ao relançar a versão anterior: ' + $_.Exception.Message)",
        "    }",
        "  }",
        "  exit 1",
        "}",
    ]
    return _reopen_same_interface("\n".join(lines) + "\n")


def _powershell_command(script: Path) -> list[str]:
    exe = shutil.which("powershell.exe") or "powershell.exe"
    return [exe, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-WindowStyle", "Hidden", "-File", str(script)]


def _launch_windows_script(script: Path) -> None:
    kwargs = _detached_kwargs()
    # Não herda o diretório da pasta do app: no Windows o cwd do processo
    # impede renomear/remover a pasta antiga durante a troca de arquivos.
    kwargs["cwd"] = tempfile.gettempdir()
    try:
        subprocess.Popen(_powershell_command(script), **kwargs)
    except OSError as exc:
        raise UpdateError(f"Não foi possível iniciar o atualizador do Windows: {exc}") from exc


def _prepare_windows_installed(release: ReleaseInfo, url: str, name: str,
                               progress: ProgressFn | None, work: Path) -> PreparedUpdate:
    setup = work / name
    sha = _expected_sha256(release, name)
    download_file(url, setup, progress=progress, expected_sha256=sha, label="Baixando instalador")
    exe = Path(sys.executable).resolve()
    pid = _current_pid()
    script = work / "liveview-update.ps1"
    log_path = _update_log_path(work)
    _write_powershell_script(
        script,
        _build_windows_installed_script(pid, setup, exe, work, log_path, release.version),
    )

    def launch() -> None:
        _launch_windows_script(script)

    _emit(progress, 100, "Atualização pronta. Reiniciando…")
    return PreparedUpdate(release.version, "windows-installed", launch, str(setup))


def _prepare_windows_portable(release: ReleaseInfo, url: str, name: str,
                              progress: ProgressFn | None, work: Path) -> PreparedUpdate:
    archive = work / name
    sha = _expected_sha256(release, name)
    download_file(url, archive, progress=progress, expected_sha256=sha,
                  end_pct=72, label="Baixando atualização")
    _emit(progress, 76, "Extraindo atualização…")
    staging_root = work / "staging"
    try:
        with zipfile.ZipFile(archive) as zf:
            for member in zf.infolist():
                # proteção contra caminhos maliciosos (zip slip)
                target = (staging_root / member.filename).resolve()
                if not str(target).startswith(str(staging_root.resolve()) + os.sep) and target != staging_root.resolve():
                    raise UpdateError("Arquivo de atualização inválido.")
            zf.extractall(staging_root)
    except zipfile.BadZipFile as exc:
        raise UpdateError("O pacote de atualização baixado está inválido.") from exc
    new_dir = None
    for candidate in (staging_root / "LiveView", staging_root):
        if (candidate / "LiveView.exe").is_file():
            new_dir = candidate
            break
    if new_dir is None:
        for exe in staging_root.rglob("LiveView.exe"):
            new_dir = exe.parent
            break
    if new_dir is None:
        raise UpdateError("O pacote portátil não contém LiveView.exe.")
    old_dir = Path(sys.executable).resolve().parent
    pid = _current_pid()
    script = work / "liveview-update.ps1"
    log_path = _update_log_path(work)
    _write_powershell_script(
        script,
        _build_windows_portable_script(pid, old_dir, new_dir, work, log_path, release.version),
    )

    def launch() -> None:
        _launch_windows_script(script)

    _emit(progress, 100, "Atualização pronta. Reiniciando…")
    return PreparedUpdate(release.version, "windows-portable", launch, str(archive))


def _build_macos_script(pid: int, target: Path, staging: Path, work: Path,
                        log_path: str, version: str) -> str:
    backup = target.with_name(f"{target.name}.old-{pid}")
    args = " --args --nova-interface" if _in_new_interface() else ""
    return (
        "#!/bin/sh\n"
        f"LOG={_sh_quote(log_path)}\n"
        'mkdir -p "$(dirname "$LOG")" 2>/dev/null || true\n'
        'log() { echo "$(date \'+%Y-%m-%d %H:%M:%S\') $*" >> "$LOG" 2>/dev/null || true; }\n'
        f"log {_sh_quote(f'=== Atualização macOS para v{version} (PID {pid}) ===')}\n"
        f"while kill -0 {pid} 2>/dev/null; do sleep 0.3; done\n"
        "sleep 0.4\n"
        f"TARGET={_sh_quote(str(target))}\n"
        f"STAGING={_sh_quote(str(staging))}\n"
        f"BACKUP={_sh_quote(str(backup))}\n"
        f"WORK={_sh_quote(str(work))}\n"
        "BACKUP_ATIVO=0\n"
        'if [ -e "$TARGET" ]; then\n'
        '  rm -rf "$BACKUP"\n'
        '  if mv "$TARGET" "$BACKUP" 2>/dev/null; then\n'
        "    BACKUP_ATIVO=1\n"
        "  else\n"
        '    log "Falha ao mover o app antigo; atualizando no lugar"\n'
        "  fi\n"
        "fi\n"
        'if ! ditto "$STAGING" "$TARGET"; then\n'
        '  log "ditto falhou; restaurando a versão anterior"\n'
        '  if [ "$BACKUP_ATIVO" = "1" ] && [ -e "$BACKUP" ]; then\n'
        '    rm -rf "$TARGET"\n'
        '    mv "$BACKUP" "$TARGET"\n'
        "  fi\n"
        f'  open "$TARGET"{args} >/dev/null 2>&1 || true\n'
        "  exit 1\n"
        "fi\n"
        'xattr -dr com.apple.quarantine "$TARGET" >/dev/null 2>&1 || true\n'
        'if [ "$BACKUP_ATIVO" = "1" ]; then rm -rf "$BACKUP"; fi\n'
        f'open "$TARGET"{args} >/dev/null 2>&1 || true\n'
        'log "Nova versão aberta."\n'
        "sleep 0.5\n"
        'rm -rf "$WORK"\n'
        'log "Atualização concluída."\n'
    )


def _prepare_macos(release: ReleaseInfo, url: str, name: str,
                   progress: ProgressFn | None, work: Path) -> PreparedUpdate:
    dmg = work / name
    sha = _expected_sha256(release, name)
    download_file(url, dmg, progress=progress, expected_sha256=sha, end_pct=74, label="Baixando atualização")
    _emit(progress, 78, "Preparando nova versão…")
    mount = work / "mnt"
    mount.mkdir(parents=True, exist_ok=True)
    attached = False
    try:
        res = subprocess.run(
            ["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mount), str(dmg)],
            capture_output=True, text=True, timeout=120,
        )
        if res.returncode != 0:
            raise UpdateError(f"Não foi possível abrir o DMG: {(res.stderr or res.stdout).strip()}")
        attached = True
        apps = list(mount.glob("*.app"))
        if not apps:
            raise UpdateError("O DMG da atualização não contém o LiveView.app.")
        staging = work / "LiveView.app"
        res = subprocess.run(["ditto", str(apps[0]), str(staging)],
                             capture_output=True, text=True, timeout=180)
        if res.returncode != 0:
            raise UpdateError(f"Não foi possível copiar o novo app: {(res.stderr or res.stdout).strip()}")
    finally:
        if attached:
            subprocess.run(["hdiutil", "detach", str(mount), "-quiet"], capture_output=True, timeout=60)
    target = _app_bundle_path()
    if target is None:
        raise UpdateError("Não foi possível localizar o LiveView.app em execução.")
    if not os.access(target.parent, os.W_OK):
        raise UpdateError(
            f"Sem permissão para atualizar {target}. Mova o LiveView.app para Aplicativos/uma pasta sua "
            "ou baixe o DMG manualmente no GitHub."
        )
    pid = _current_pid()
    script = work / "liveview-update.sh"
    log_path = _update_log_path(work)
    script.write_text(
        _build_macos_script(pid, target, staging, work, log_path, release.version),
        encoding="utf-8",
    )
    try:
        script.chmod(0o755)
    except OSError:
        pass

    def launch() -> None:
        subprocess.Popen(["/bin/sh", str(script)], **_detached_kwargs())

    _emit(progress, 100, "Atualização pronta. Reiniciando…")
    return PreparedUpdate(release.version, "macos-app", launch, str(dmg))


def _prepare_appimage(release: ReleaseInfo, url: str, name: str,
                      progress: ProgressFn | None, _work: Path) -> PreparedUpdate:
    target = Path((os.environ.get("LIVEVIEW_APPIMAGE") or os.environ.get("APPIMAGE") or "").strip())
    if not target.is_file():
        raise UpdateError("Não foi possível localizar o arquivo AppImage em execução.")
    sha = _expected_sha256(release, name)
    tmp = target.with_name(f".{target.name}.update.part")
    try:
        tmp.parent.mkdir(parents=True, exist_ok=True)
        download_file(url, tmp, progress=progress, expected_sha256=sha, end_pct=94, label="Baixando atualização")
    except PermissionError as exc:
        raise UpdateError("Sem permissão para gravar ao lado do AppImage. Mova-o para uma pasta sua e tente novamente.") from exc
    try:
        tmp.chmod(0o755)
    except OSError:
        pass

    def launch() -> None:
        os.replace(tmp, target)
        _spawn_now([str(target), *sys.argv[1:]])

    shutil.rmtree(_work, ignore_errors=True)
    _emit(progress, 100, "Atualização pronta. Reiniciando…")
    return PreparedUpdate(release.version, "appimage", launch, str(target))


def _prepare_arch(release: ReleaseInfo, url: str, name: str,
                  progress: ProgressFn | None, work: Path) -> PreparedUpdate:
    pkg = work / name
    sha = _expected_sha256(release, name)
    download_file(url, pkg, progress=progress, expected_sha256=sha, end_pct=90, label="Baixando atualização")
    _emit(progress, 93, "Instalando pacote (autorização necessária)…")
    pkexec = shutil.which("pkexec")
    if pkexec:
        cmd = [pkexec, "pacman", "-U", "--noconfirm", str(pkg)]
    else:
        sudo = shutil.which("sudo")
        if not sudo:
            raise UpdateError(f"Baixe e instale manualmente com: sudo pacman -U {pkg}")
        cmd = [sudo, "-n", "pacman", "-U", "--noconfirm", str(pkg)]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(f"Falha ao instalar o pacote: {exc}") from exc
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()
        if "not authorized" in detail.lower() or "dismissed" in detail.lower():
            raise UpdateError("Autorização cancelada. A atualização não foi instalada.")
        raise UpdateError(f"Falha ao instalar o pacote ({detail or 'código ' + str(res.returncode)}).")
    _emit(progress, 100, "Atualização instalada. Reiniciando…")
    launcher = Path("/usr/bin/liveview")
    if launcher.is_file() and os.access(launcher, os.X_OK):
        command = [str(launcher), *sys.argv[1:]]
    else:
        command = [sys.executable, "-m", "liveview", *sys.argv[1:]]
    shutil.rmtree(work, ignore_errors=True)
    return PreparedUpdate(release.version, "arch-package", lambda: _spawn_now(command), str(pkg))


def _prepare_source(release: ReleaseInfo, url: str, _name: str,
                    progress: ProgressFn | None, work: Path) -> PreparedUpdate:
    archive = work / f"source-{release.version}.tar.gz"
    download_file(url, archive, progress=progress, end_pct=82, label="Baixando código da nova versão")
    _emit(progress, 86, "Atualizando arquivos do LiveView…")
    pkg_dir = Path(__file__).resolve().parent
    try:
        if not os.access(pkg_dir, os.W_OK):
            raise UpdateError(
                f"Sem permissão para atualizar {pkg_dir}. Instale como pacote do sistema (Arch) "
                "ou use o AppImage para receber atualizações automáticas."
            )
        extract = work / "src"
        extract.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive, "r:gz") as tf:
            for member in tf.getmembers():
                target = (extract / member.name).resolve()
                if not str(target).startswith(str(extract.resolve()) + os.sep) and target != extract.resolve():
                    raise UpdateError("Arquivo de atualização inválido.")
            try:
                tf.extractall(extract, filter="data")
            except TypeError:
                tf.extractall(extract)
        candidates = list(extract.glob("*/liveview/__init__.py"))
        if not candidates:
            raise UpdateError("O código baixado não contém o pacote liveview.")
        new_pkg = candidates[0].parent
        init_text = (new_pkg / "__init__.py").read_text(encoding="utf-8", errors="replace")
        if f'__version__ = "{release.version}"' not in init_text and f"__version__ = '{release.version}'" not in init_text:
            m = re.search(r'__version__\s*=\s*["\']([^"\']+)', init_text)
            found = m.group(1) if m else "?"
            if not is_newer(found, __version__) and found != release.version:
                raise UpdateError("A versão baixada do GitHub não corresponde à release anunciada.")
        backup = work / "backup-liveview"
        shutil.copytree(pkg_dir, backup, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        try:
            shutil.copytree(
                new_pkg, pkg_dir, dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            for pycache in pkg_dir.rglob("__pycache__"):
                shutil.rmtree(pycache, ignore_errors=True)
        except Exception:
            # restaura o backup em caso de falha no meio da cópia
            try:
                shutil.copytree(backup, pkg_dir, dirs_exist_ok=True)
            except Exception:  # noqa: BLE001
                pass
            raise
    except PermissionError as exc:
        raise UpdateError("Sem permissão para atualizar os arquivos do LiveView.") from exc
    shutil.rmtree(work, ignore_errors=True)
    _emit(progress, 100, "Atualização pronta. Reiniciando…")
    return PreparedUpdate(
        release.version, "source",
        lambda: _spawn_now([sys.executable, "-m", "liveview", *sys.argv[1:]]),
        str(pkg_dir),
    )


def prepare_update(release: ReleaseInfo, *, progress: ProgressFn | None = None,
                   kind: str | None = None) -> PreparedUpdate:
    """Baixa e prepara a atualização para a release informada."""
    kind = kind or detect_install_kind()
    name, url = select_asset(release, kind)
    _emit(progress, 0, f"Baixando LiveView {release.version}…")
    work = Path(tempfile.mkdtemp(prefix="liveview-update-"))
    try:
        if kind == "windows-installed":
            return _prepare_windows_installed(release, url, name, progress, work)
        if kind == "windows-portable":
            return _prepare_windows_portable(release, url, name, progress, work)
        if kind == "macos-app":
            return _prepare_macos(release, url, name, progress, work)
        if kind == "appimage":
            return _prepare_appimage(release, url, name, progress, work)
        if kind == "arch-package":
            return _prepare_arch(release, url, name, progress, work)
        if kind == "source":
            return _prepare_source(release, url, name, progress, work)
        raise UpdateError(f"Tipo de instalação não suportado: {kind}")
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        # remove download parcial do AppImage, se existir
        if kind == "appimage":
            try:
                target = Path((os.environ.get("LIVEVIEW_APPIMAGE") or os.environ.get("APPIMAGE") or "").strip())
                target.with_name(f".{target.name}.update.part.part").unlink()
            except OSError:
                pass
            try:
                target.with_name(f".{target.name}.update.part").unlink()
            except Exception:  # noqa: BLE001
                pass
        raise


def update_cache_dir() -> Path:
    path = config.cache_dir() / "updates"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path
