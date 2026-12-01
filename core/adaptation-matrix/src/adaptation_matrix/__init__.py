"""adaptation-matrix: transaction costs measured from Massive trades and NBBO quotes.

Public API:
    AdaptationMatrix(root=None, settings=None, store=None, ingestor=None, vinculum=None)
        reads: daily(), minute(), buckets(), trades(), days(), status()
        work:  schedule(), estimate(), run(), measure_stored()
        fits:  calibration_inputs(), calibrate() -> Calibration (FittedSpread, tables)
    load_settings(), Settings, ConfigError, BusyError, NothingMeasured, RunResult
    measure_block(trades, quotes, open_ns, close_ns, interp, keep, official) -> DayBlock
    schedule(sessions, end, recent_months)       the day plan as a frame
    MEASURE_VERSION
"""

from ocular_implant import BusyError

from ._calibrate import Calibration, FittedSpread
from ._config import ConfigError, Settings, load_settings
from ._layout import NothingMeasured
from ._measure import DayBlock, measure_block
from ._run import MEASURE_VERSION, RunResult
from ._schedule import schedule
from ._store import AdaptationMatrix

__all__ = ["MEASURE_VERSION", "AdaptationMatrix", "BusyError", "Calibration", "ConfigError", "DayBlock",
           "FittedSpread", "NothingMeasured", "RunResult", "Settings",
           "load_settings", "measure_block", "schedule"]
