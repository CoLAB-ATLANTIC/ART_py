import datetime
import re

from pathlib import Path

import utils.file_modifier as file_modifier
from common.model_base import ModelBase


class NonStandardModel(ModelBase):
    """ Model that ART does not run itself: only the pre-processing and post-processing blocks of the yaml
    are executed for every period.
    """

    def __init__(self, art, name):
        super().__init__(art, name)
        self.config = self.yaml['OVERTOP']

    def run_model(self):
        model_log_file = Path(self.yaml['ART']['LOG']['FOLDER_PATH']) / "Overtop" / f"{self.current_initial_date.strftime('%Y-%m-%d')}.log"
        if not model_log_file.exists():
            model_log_file.parent.mkdir(parents=True, exist_ok=True)
            model_log_file.touch()


        file_path = self.work_dir / "work" / "Runup" / "overtop_processor.dat"
        start = file_modifier.date_to_midnight_date(self.current_initial_date)
        end = file_modifier.date_to_midnight_date(self.current_final_date)
        file_modifier.modify_start_dat_date(file_path, start, self.logger)
        self.logger.info(f"Changed START of {file_path} to {start}")
        file_modifier.modify_end_dat_date(file_path, end, self.logger)
        self.logger.info(f"Changed END of {file_path} to {end}")

        executable_command = 'overtop_processor.py'
        self.work_dir = self.work_dir / "work" / "Runup"
        self.run_executable(executable_command, self.work_dir, model_log_file)