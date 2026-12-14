import os
import subprocess
from pathlib import Path

from common.model_base import ModelBase


class XBeach(ModelBase):
    """Run XBeach from the directory containing params.txt (XBEACH.MAIN_PATH).

    Set DOCKER_IMAGE to use an image that runs XBeach by default, or set
    EXE_PATH to run a local executable. Run output is written to xbeach.log.
    """

    def __init__(self, art):
        super().__init__(art, "XBeach")
        self.config = self.yaml['XBEACH']

    def run_model(self):
        model_log_file = Path(self.yaml['ART']['LOG']['FOLDER_PATH']) / "XBeach" / f"{self.current_initial_date.strftime('%Y-%m-%d')}.log"

        if not model_log_file.exists():
            model_log_file.parent.mkdir(parents=True, exist_ok=True)
            model_log_file.touch()

        executable_command = 'xbeach params.txt'
        self.work_dir = self.work_dir / "run" / f"{self.current_initial_date.strftime('%Y-%m-%d')}_{self.current_final_date.strftime('%Y-%m-%d')}"
        self.run_executable(executable_command, self.work_dir, model_log_file)