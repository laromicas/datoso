"""Logging configuration for datoso."""
import logging
import sys

from datoso.helpers import Bcolors

from . import paths
from .configuration import config

log_level = config['LOG'].get('LogLevel', logging.DEBUG)
formatter = logging.Formatter('[%(asctime)s - %(levelname)s] - %(message)s', '%Y-%m-%d %H:%M:%S')

class TrimmedFileHandler(logging.FileHandler):
    """File handler that removes color codes from the log message."""

    def emit(self, record: str) -> None:
        """Emit a record.

        If a formatter is specified, it is used to format the record.
        The record is then written to the stream with a trailing newline.  If
        exception information is present, it is formatted using
        traceback.print_exception and appended to the stream.  If the stream
        has an 'encoding' attribute, it is used to determine how to do the
        output to the stream.
        """
        # Get the log message
        msg = self.format(record).strip()

        # Write the trimmed message to the file
        if msg:
            try:
                self.stream.write(Bcolors.remove_color(msg) + self.terminator)
                self.flush()
            except Exception:  # noqa: BLE001
                self.handleError(record)



class LiveLine:
    """Tracks an unfinished status line on stdout (``Processing …``), so log lines start below it."""

    open = False

    @classmethod
    def write(cls, text: str) -> None:
        """Print ``text`` as the unfinished line."""
        print(text, end=' ', flush=True)
        cls.open = True

    @classmethod
    def end(cls) -> None:
        """Finish the unfinished line, if there is one."""
        if cls.open:
            print(flush=True)
            cls.open = False


class ConsoleHandler(logging.StreamHandler):
    """Log lines for the console: one per record, on stderr, warnings and errors colored.

    stderr is looked up at write time (unless a stream was set), so rich progress bars that redirect it print the
    lines above the bars.
    """

    def __init__(self) -> None:  # noqa: D107
        self._stream = None
        super().__init__()

    @property
    def stream(self) -> object:  # noqa: D102
        return self._stream or sys.stderr

    @stream.setter
    def stream(self, value: object) -> None:
        self._stream = None if value is sys.stderr else value

    def emit(self, record: logging.LogRecord) -> None:
        """Write the record on its own line."""
        try:
            msg = self.format(record).strip('\n')
            if not msg:
                return
            color = Bcolors.FAIL if record.levelno >= logging.ERROR else \
                Bcolors.WARNING if record.levelno >= logging.WARNING else ''
            if color:
                msg = f'{color}{msg}{Bcolors.ENDC}'
            LiveLine.end()
            self.stream.write(msg + self.terminator)
            self.flush()
        except RecursionError:
            raise
        except Exception:  # noqa: BLE001
            self.handleError(record)


TrimmedStreamHandler = ConsoleHandler  # pre-2.0 name

# Get root logger
logger = logging.getLogger()
logger.setLevel(logging.DEBUG)

def enable_logging() -> None:
    """Enable logging to file."""
    log_file = paths.log_file()
    log_file.parent.mkdir(parents=True, exist_ok=True)
    file_handler = TrimmedFileHandler(log_file)
    file_handler.setLevel(log_level)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

# Create a file handler
if config.getboolean('LOG', 'Logging', fallback=False):
    enable_logging()

# Create a stream handler
stream_handler = ConsoleHandler()
stream_handler.setLevel(logging.INFO)
if config.getboolean('COMMAND', 'Verbose', fallback=False):
    stream_handler.setLevel(logging.DEBUG)
if config.getboolean('COMMAND', 'Quiet', fallback=False):
    stream_handler.setLevel(logging.WARNING)
logger.addHandler(stream_handler)

def set_verbosity(verbosity: int | str) -> None:
    """Set the log level of the stream handler."""
    stream_handler.setLevel(verbosity)

def set_quiet() -> None:
    """Set the log level of the stream handler to warning."""
    stream_handler.setLevel(logging.WARNING)

def set_verbose() -> None:
    """Set the log level of the stream handler to debug."""
    stream_handler.setLevel(logging.DEBUG)

def get_verbosity() -> int:
    """Get the log level of the stream handler."""
    return stream_handler.level

def get_file_level() -> int:
    """Get the log level of the file handler."""
    for handler in logger.handlers:
        if isinstance(handler, TrimmedFileHandler):
            return handler.level
    return None
