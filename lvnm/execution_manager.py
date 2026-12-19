import re
import sys
import subprocess
import threading
import config
import logging
import shlex
from settings_manager import SettingsManager

settings = SettingsManager()
logger = logging.getLogger(__name__)

class ExecutionManager:

    FILTERED_PATTERNS = [
        "err:font:alloc_font_handle out of realized font handles", # Textractor million line spam
    ]

    # Terminal color codes
    ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m")
    
    @staticmethod
    def _get_verbosity_env(base_env: dict) -> dict:
        """Augments environment variables based LOG_LEVEL."""
        env = base_env.copy()
        log_level = settings.get(config.USER_CONF_LOG_LEVEL, "info").upper()

        if log_level == "DEBUG":
            # Show everything
            env["UMU_LOG"] = "1"
            # errors + everything
            #env["WINEDEBUG"] = "err+all"
            env["DXVK_LOG_LEVEL"] = "info"
            env["STEAM_LINUX_RUNTIME_VERBOSE"] = "0"
        
        elif log_level == "INFO":
            # Show only errors and major fixmes
            #env["WINEDEBUG"] = "-all,err+all,fixme+all"
            env["UMU_LOG"] = "0"
            env["STEAM_LINUX_RUNTIME_VERBOSE"] = "0"
            
        elif log_level == "ERROR":
            # Only errors
            #env["WINEDEBUG"] = "-all,err+all"
            env["UMU_LOG"] = "0"
            env["STEAM_LINUX_RUNTIME_VERBOSE"] = "0"
            env["PRESSURE_VESSEL_VERBOSE"] = "0"
            env["G_MESSAGES_DEBUG"] = ""
            
        return env

    @staticmethod
    def run(cmd, env, wait=True, check=True, suppress_codes=None, cwd=None, log_callback=None, detached=True, pass_fds=()):
        """
        Executes a command with automatic verbosity management.
        
        Args:
            cmd (list): Command to run.
            env (dict): Base environment.
            wait (bool): If True, blocks until finished. If False, returns Popen object.
            check (bool): If True and wait is True, raises error on non-zero exit.
            suppress_codes (list): List of exit codes to treat as success
            cwd: Sets the current directory before the child is executed (useful for some VNs)
            log_callback: Callback to store the log in gamerunner.
            detached: hopefully this helps
            pass_fds: File descriptors that must remain open in the child process.
        """
        if suppress_codes is None:
            suppress_codes = []

        # Apply automatic verbosity overrides
        final_env = ExecutionManager._get_verbosity_env(env)

        logger.info(f"Executing: {' '.join(cmd)}")
        logger.debug(f"running in cwd {cwd}")

        # Start Process
        # We merge stderr into stdout for cleaner unified logging
        proc = subprocess.Popen(
            cmd,
            env=final_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=False,
            universal_newlines=False,
            bufsize=0,
            cwd=cwd,
            start_new_session=detached,
            pass_fds=pass_fds,
        )

        # Handle Logging (Threaded to prevent pipe clogs)
        def log_reader(pipe):
            try:
                for line in iter(pipe.readline, b''):
                    if not line:
                        continue
                    try:
                        decoded_line = line.decode('utf-8')
                    except UnicodeDecodeError:
                        # CP932 (Shift-JIS) for some wine cases
                        decoded_line = line.decode('cp932', errors='replace')

                    stripped = ExecutionManager.ANSI_ESCAPE_RE.sub("", decoded_line).strip()

                    # Filter wine logs
                    if any(pattern in stripped for pattern in ExecutionManager.FILTERED_PATTERNS):
                        continue
                    
                    if settings.get(config.USER_CONF_LOGS_WINE, True):
                        logger.info(stripped)

                    if log_callback:
                        log_callback(stripped)
            except Exception as e:
                logger.error(f"Log Thread Error: {e}")
            finally:
                pipe.close()

        logger_thread = threading.Thread(target=log_reader, args=(proc.stdout,), daemon=True)
        logger_thread.start()

        # Return or Wait
        if not wait:
            return proc # Returns the handle for GameRunner to track

        proc.wait()

        if check and proc.returncode != 0 and proc.returncode not in suppress_codes:
            raise subprocess.CalledProcessError(proc.returncode, cmd)

        return proc.returncode

    @staticmethod
    def run_windows(cmd, env, wait=True, check=True, suppress_codes=None, cwd=None, log_callback=None, detached=True):
        """Execute a native Windows process."""
        if suppress_codes is None:
            suppress_codes = []

        final_env = ExecutionManager._get_verbosity_env(env)
        logger.info("Executing Windows process: %s", subprocess.list2cmdline(cmd))
        logger.debug("running in cwd %s", cwd)

        creationflags = 0
        if detached and sys.platform == "win32":
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP

        proc = subprocess.Popen(
            cmd,
            env=final_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=False,
            universal_newlines=False,
            bufsize=0,
            cwd=cwd,
            creationflags=creationflags,
        )

        def log_reader(pipe):
            try:
                for line in iter(pipe.readline, b""):
                    if not line:
                        continue
                    try:
                        decoded_line = line.decode("utf-8")
                    except UnicodeDecodeError:
                        decoded_line = line.decode("cp932", errors="replace")
                    stripped = ExecutionManager.ANSI_ESCAPE_RE.sub("", decoded_line).strip()
                    if settings.get(config.USER_CONF_LOGS_WINE, True):
                        logger.info(stripped)
                    if log_callback:
                        log_callback(stripped)
            except Exception as error:
                logger.error("Windows log thread error: %s", error)
            finally:
                pipe.close()

        threading.Thread(target=log_reader, args=(proc.stdout,), daemon=True).start()
        if not wait:
            return proc

        proc.wait()
        if check and proc.returncode != 0 and proc.returncode not in suppress_codes:
            raise subprocess.CalledProcessError(proc.returncode, cmd)
        return proc.returncode

    @staticmethod
    def run_detached(cmd, env, cwd=None, startup_grace=5, suppress_stdout=True):
        """
        Launches a fully detached.
        Catch launch failures.
        Returns the Popen object  or None ifthe process couldn't even be started.
        """
        logger.info(f"Executing (detached): {' '.join(cmd)}")

        try:
            proc = subprocess.Popen(
                cmd,
                env=env,
                cwd=cwd,
                stdout=subprocess.DEVNULL if suppress_stdout else subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                start_new_session=True
            )
        except Exception as e:
            logger.error(f"Failed to launch detached process '{shlex.join(cmd)}': {e}")
            return None

        def _log_output(stdout_output, stderr_output):
            if not suppress_stdout and stdout_output and stdout_output.strip():
                logger.info(f"Detached process {proc.pid} output: {stdout_output.strip()}")
            if stderr_output and stderr_output.strip():
                logger.debug(f"Detached process {proc.pid} stderr: {stderr_output.strip()}")

        try:
            stdout_output, stderr_output = proc.communicate(timeout=startup_grace)
            _log_output(stdout_output, stderr_output)

            if proc.returncode != 0:
                logger.error(f"run_detached exited during startup (exit code {proc.returncode}): {(stderr_output or '').strip()}")

        except subprocess.TimeoutExpired:
            # Still running: keep draining its pipes until it exits, which also reaps it so it doesn't stay as a zombie.
            # Only waiting would leave the pipes unread, and once one fills up the process blocks on its next write.
            def _reap():
                stdout_output, stderr_output = proc.communicate()
                _log_output(stdout_output, stderr_output)
            threading.Thread(target=_reap, daemon=True, name=f"reap-{proc.pid}").start()


        return proc