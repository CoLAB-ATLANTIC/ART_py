import datetime
import os
import re
import shutil
import tempfile
from pathlib import Path

from common.model_base import ModelBase

SHEL_NML_FILENAME = "ww3_shel.nml"
OUNF_NML_FILENAME = "ww3_ounf.nml"
ATMOSPHERE_INP_FILENAME = "Atmosphere.inp"
NEST_OUTPUT_FILENAME = "nest1.ww3"
NEST_INPUT_FILENAME = "nest.ww3"
RESTART_INPUT_FILENAME = "restart.ww3"
RESTART_OUTPUT_FILENAME = "restart001.ww3"
RESTART_STORE_DATE_FORMAT = "%Y%m%d_%H%M%S"
ARCHIVE_DATE_FORMAT = "%Y%m%d"
WW3_LOG_FILENAME = "log.ww3"
SHEL_OUTPUT_DATE_TYPES = ("DATE%FIELD", "DATE%POINT", "DATE%RESTART", "DATE%BOUNDARY")
METEO_FILE_DATE_FORMAT = "%Y-%m-%d"
GFS_RAW_DATE_FORMAT = "%Y%m%d%H"
DAT_ENCODING = "latin-1"
WW3_ERROR_PATTERN = re.compile(r"\*\*\* WAVEWATCH III ERROR")
CLASSIC_STDIN_STEPS = {"ww3_prep", "ww3_strt"}


def gfs_resolution_token(resolution):
    """0.25 -> '0p25', 0.5 -> '0p5' (the legacy file-name form, e.g. Gfs_0p5_...)."""
    return format(float(resolution), "g").replace(".", "p")


def set_dat_keyword(content, key, value):
    """Replace the value of an existing keyword in a MOHID .dat file."""
    pattern = re.compile(r"(?m)^(" + re.escape(key) + r"\s*:[ \t]*)[^\r\n]*")
    return pattern.sub(lambda m: m.group(1) + value, content)


class WW3(ModelBase):
    """Run configured WaveWatch III steps for each ART period.

    A single case uses DATA_PATH (or MAIN_PATH). MODELS runs nested cases
    parent-first. The period lifecycle, processing blocks and triggers come
    from ModelBase.
    """

    def __init__(self, art):
        super().__init__(art, "WW3")
        self.config = self.yaml['WW3']
        self.log_dir = Path(self.yaml['ART']['LOG']['FOLDER_PATH']).expanduser()

    def get_grids(self):
        """Return resolved grid configs in YAML order, with each parent before its children."""
        models = self.config.get('MODELS')
        if models is not None:
            if not isinstance(models, dict):
                raise ValueError("WW3.MODELS must be a mapping of model keys to grid configurations.")
            grids = list(models.values())
            section = "WW3.MODELS"
        else:
            grids = self.config.get('GRIDS') or []
            if not isinstance(grids, list):
                raise ValueError("WW3.GRIDS must be a list of grid configurations.")
            section = "WW3.GRIDS"

        nested = bool(grids)
        if not grids:
            data_path = self.config.get('DATA_PATH') or self.config.get('MAIN_PATH')
            if not data_path:
                raise ValueError("WW3 requires DATA_PATH, MAIN_PATH or MODELS.")
            grids = [{'NAME': None, 'DATA_PATH': data_path}]

        resolved_grids = []
        seen = set()
        for grid in grids:
            if not isinstance(grid, dict):
                raise ValueError(f"{section} entries must be grid configurations.")
            name = grid.get('NAME')
            parent = grid.get('PARENT')
            if nested and (not isinstance(name, str) or not re.fullmatch(r"[\w.-]+", name)
                           or name in {".", ".."} or name in seen):
                raise ValueError(f"{section} requires a unique grid name, got {name!r}.")
            if parent and (not isinstance(parent, str) or parent not in seen):
                raise ValueError(f"WW3 grid {name} has PARENT {parent}, which must be listed before it.")
            if not grid.get('DATA_PATH'):
                raise ValueError(f"WW3 grid {name} requires DATA_PATH.")
            data_path = Path(grid['DATA_PATH']).expanduser().resolve()
            if not data_path.is_dir():
                raise ValueError(f"WW3 working directory does not exist: {data_path}")
            resolved_grids.append({**grid, 'DATA_PATH': data_path})
            seen.add(name)

        return resolved_grids

    def run_model(self):
        image = self.config.get('DOCKER_IMAGE', None)
        steps = ['ww3_grid', 'ww3_prep', 'ww3_shel', 'ww3_ounf']
        
        # if any(not isinstance(step, str) or not re.fullmatch(r"ww3_[a-z0-9_]+", step) for step in steps):
        #     raise ValueError("WW3.STEPS entries must be WaveWatch III executable names (ww3_*).")

        grids = self.get_grids()
        print(grids)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        runs_shel = "ww3_shel" in steps
        parents = {grid['PARENT'] for grid in grids if grid.get('PARENT')} if runs_shel else set()
        data_paths = {grid['NAME']: grid['DATA_PATH'] for grid in grids}
        restart_root = self.config.get('RESTART_PATH') if runs_shel else None
        archive_root = self.config.get('ARCHIVE_PATH')

        for grid in grids:
            name = grid['NAME']
            data_path = grid['DATA_PATH']
            restart_store = self.restart_store_path(restart_root, name) if restart_root else None
            if name:
                self.logger.info(f"WW3 grid: {name}")

            for step in steps:
                if step == "ww3_shel":
                    if grid.get('PARENT'):
                        self.stage_nest(data_paths[grid['PARENT']], data_path)
                    if name in parents:
                        (data_path / NEST_OUTPUT_FILENAME).unlink(missing_ok=True)
                    if restart_store is not None:
                        self.stage_restart(restart_store, data_path, self.config.get('WARMUP_DAYS'))
                        (data_path / RESTART_OUTPUT_FILENAME).unlink(missing_ok=True)
                    self.rewrite_shel_dates(data_path / SHEL_NML_FILENAME)
                elif step == "ww3_ounf":
                    self.rewrite_ounf_dates(data_path / OUNF_NML_FILENAME)
                    if archive_root:
                        for path in self.expected_netcdf_files(data_path):
                            path.unlink(missing_ok=True)
                print(image,data_path,step,name)
                self.run_step(image, data_path, step, name)

            if name in parents and not (data_path / NEST_OUTPUT_FILENAME).is_file():
                raise ValueError(f"WW3 parent grid {name} produced no {NEST_OUTPUT_FILENAME}. "
                                 "Check DATE%BOUNDARY and the OUTBND namelists.")

            if restart_store is not None:
                self.store_restart(data_path, restart_store)
            if archive_root:
                self.archive_outputs(Path(archive_root).expanduser(), name, data_path, steps)

    def archive_outputs(self, archive_root, grid_name, data_path, steps):
        """Moves this cycle's daily NetCDF and copies log.ww3 + the ART step logs to
        <ARCHIVE_PATH>/<grid>/<start>_<end>/, replacing that folder if a previous
        run of the same cycle left one. Raises if ww3_ounf ran but one of the
        expected daily files is missing.
        """
        cycle_name = (self.current_initial_date.strftime(ARCHIVE_DATE_FORMAT) + "_" +
                      self.current_final_date.strftime(ARCHIVE_DATE_FORMAT))
        target = (archive_root / grid_name if grid_name else archive_root) / cycle_name

        netcdf_files = self.expected_netcdf_files(data_path) if "ww3_ounf" in steps else []
        missing = [path.name for path in netcdf_files if not path.is_file()]
        if missing:
            raise ValueError("ww3_ounf in " + str(data_path) + " did not write " + ", ".join(missing) +
                              " - check FIELD%TIMESPLIT = 8 (daily files) in its " + OUNF_NML_FILENAME + ".")

        log_files = [data_path / WW3_LOG_FILENAME] + [self.step_log_path(step, grid_name) for step in steps]
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".ww3-") as staging:
            new_archive = Path(staging) / "new"
            previous_archive = Path(staging) / "previous"
            new_archive.mkdir()
            for path in [*netcdf_files, *(path for path in log_files if path.is_file())]:
                shutil.copyfile(path, new_archive / path.name)
            if target.exists():
                target.rename(previous_archive)
            try:
                new_archive.rename(target)
            except OSError:
                if previous_archive.exists():
                    previous_archive.rename(target)
                raise

        for path in netcdf_files:
            path.unlink()

        self.logger.info("Archived " + str(len(netcdf_files)) + " NetCDF file(s) and logs to " + str(target))

    def expected_netcdf_files(self, data_path):
        """<FILE%PREFIX>YYYYMMDD.nc in data_path for every day of the cycle (the
        cycle-end record is left out by FIELD%TIMECOUNT, so the end day is too)."""
        content = (data_path / OUNF_NML_FILENAME).read_text(encoding=DAT_ENCODING)
        prefix_match = re.search(r"(?mi)^\s*FILE%PREFIX\s*=\s*'([^']*)'", content)
        prefix = prefix_match.group(1) if prefix_match else "ww3."
        if "/" in prefix or "\\" in prefix:
            raise ValueError("WW3 output archiving requires a filename prefix in FILE%PREFIX.")

        files = []
        day = self.current_initial_date.replace(hour=0, minute=0, second=0, microsecond=0)
        while day < self.current_final_date:
            files.append(data_path / (prefix + day.strftime("%Y%m%d") + ".nc"))
            day += datetime.timedelta(days=1)
        return files

    @staticmethod
    def restart_store_path(restart_root, grid_name):
        """<RESTART_PATH>/<grid NAME>, or RESTART_PATH itself for a single unnamed grid."""
        root = Path(restart_root).expanduser()
        return root / grid_name if grid_name else root

    def stage_restart(self, restart_store, data_path, warmup_days=None):
        """Loads the stored restart valid at the cycle's start as restart.ww3. With
        none stored, removes any restart.ww3 left in the folder (it would hold some
        other date's state) so ww3_shel cold-starts from calm instead.

        warmup_days (WW3.WARMUP_DAYS) limits when that cold start is acceptable:
        always with an empty store (the grid's very first run), otherwise only for
        cycles starting less than warmup_days after the first cycle ever run (the
        oldest stored restart minus one cycle). Later, a missing restart raises.
        None = cold start always allowed (warning only).
        """
        valid_time = self.current_initial_date.strftime(RESTART_STORE_DATE_FORMAT)
        source = restart_store / ("restart_" + valid_time + ".ww3")
        target = data_path / RESTART_INPUT_FILENAME
        if source.exists():
            shutil.copy(source, target)
            self.logger.info("Staged " + str(source) + " as " + str(target))
            return

        message = "No restart valid at " + valid_time + " in " + str(restart_store)
        if warmup_days is not None:
            first_cycle_start = self.first_stored_cycle_start(restart_store)
            if first_cycle_start is not None:
                warmup_end = first_cycle_start + datetime.timedelta(days=warmup_days)
                if self.current_initial_date >= warmup_end:
                    raise ValueError(
                        message + ", and the warm-up period (WW3.WARMUP_DAYS = " + str(warmup_days) +
                        " from the first cycle, " + first_cycle_start.strftime("%Y-%m-%d") + ") ended on " +
                        warmup_end.strftime("%Y-%m-%d") + ". A restart is mandatory now: put the right "
                        "restart file in the store, or (on purpose) start a new warm-up by moving the "
                        "store's old restart files away or raising WARMUP_DAYS.")
                message += " (warm-up until " + warmup_end.strftime("%Y-%m-%d") + ")"
            else:
                message += " (empty store: first run)"

        target.unlink(missing_ok=True)
        self.logger.warning(message + " - " + str(data_path) + " cold-starts from calm this cycle.")

    def first_stored_cycle_start(self, restart_store):
        """Start of the first cycle that ever wrote to this store: the oldest stored
        restart's valid time minus one cycle length. None if the store is empty."""
        times = []
        for path in restart_store.glob("restart_*.ww3"):
            try:
                times.append(datetime.datetime.strptime(path.stem[len("restart_"):], RESTART_STORE_DATE_FORMAT))
            except ValueError:
                continue   # not one of ours
        if not times:
            return None
        return min(times) - (self.current_final_date - self.current_initial_date)

    def store_restart(self, data_path, restart_store):
        """Saves this cycle's restart001.ww3 as the restart valid at the cycle's end."""
        source = data_path / RESTART_OUTPUT_FILENAME
        if not source.exists():
            raise ValueError("ww3_shel in " + str(data_path) + " wrote no " + RESTART_OUTPUT_FILENAME +
                              " - check DATE%RESTART in its ww3_shel.nml.")
        valid_time = self.current_final_date.strftime(RESTART_STORE_DATE_FORMAT)
        restart_store.mkdir(parents=True, exist_ok=True)
        target = restart_store / ("restart_" + valid_time + ".ww3")
        with tempfile.TemporaryDirectory(dir=restart_store, prefix=".ww3-") as staging:
            temporary_restart = Path(staging) / target.name
            shutil.copyfile(source, temporary_restart)
            temporary_restart.replace(target)
        self.logger.info("Stored " + str(source) + " as " + str(target))

    def stage_nest(self, parent_data_path, data_path):
        """Copies the parent's boundary spectra (nest1.ww3) into the child as nest.ww3."""
        source = parent_data_path / NEST_OUTPUT_FILENAME
        if not source.exists():
            raise ValueError("No " + NEST_OUTPUT_FILENAME + " in " + str(parent_data_path) +
                              " to force the nested grid in " + str(data_path) + ".")
        shutil.copy(source, data_path / NEST_INPUT_FILENAME)
        self.logger.info("Staged " + str(source) + " as " + str(data_path / NEST_INPUT_FILENAME))

    def _run_pre_processing(self, repeat_index):
        meteo = self.config.get('METEO') or {}
        if not meteo:
            super()._run_pre_processing(repeat_index)
            return

        grids = self.get_grids()
        resolution = "0p25"
        if meteo.get('SOURCES'):
            source = self.select_gfs_source(meteo['SOURCES'])
            resolution = gfs_resolution_token(source['GFS_RESOLUTION'])
            self.apply_gfs_source(source)

        super()._run_pre_processing(repeat_index)
        self.stage_meteo(grids, Path(meteo['HDF5_TO_WW3_OUTPUT_PATH']).expanduser(), resolution)

    def stage_meteo(self, grids, output_folder, resolution):
        for grid in grids:
            template = grid.get('METEO_FILE')
            if template:
                source = output_folder / template.format(
                    start=self.current_initial_date.strftime(METEO_FILE_DATE_FORMAT),
                    end=self.current_final_date.strftime(METEO_FILE_DATE_FORMAT),
                    res=resolution,
                )
                if not source.is_file():
                    raise ValueError(f"Expected WW3 wind file {source} after PRE_PROCESSING.")
            else:
                if len(grids) != 1:
                    raise ValueError("WW3 nested grids require METEO_FILE for each grid when METEO is enabled.")
                source = max(output_folder.glob("*.inp"), key=lambda path: path.stat().st_mtime, default=None)
                if source is None:
                    raise ValueError(f"No WW3 wind .inp file found in {output_folder} after PRE_PROCESSING.")

            target = grid['DATA_PATH'] / ATMOSPHERE_INP_FILENAME
            if source.resolve() != target.resolve():
                shutil.copyfile(source, target)
            self.logger.info(f"Staged {source} as {target}")

    def select_gfs_source(self, sources):
        """First of WW3.METEO.SOURCES whose raw daily GFS file exists for this cycle.
        Raises if none does - better than running on some other day's winds.
        """
        tried = []
        for source in sources:
            folder = Path(source['INTERPOLATE_FROM']).expanduser()
            if source.get('YEAR_MONTH_FOLDERS', True):
                folder = folder / self.current_initial_date.strftime("%Y") / self.current_initial_date.strftime("%m")
            raw_file = folder / ("Gfs_" + gfs_resolution_token(source['GFS_RESOLUTION']) + "_" +
                                 self.current_initial_date.strftime(GFS_RAW_DATE_FORMAT) + "_" +
                                 self.current_final_date.strftime(GFS_RAW_DATE_FORMAT) + ".hdf5")
            if raw_file.exists():
                self.logger.info("GFS source for this cycle: " + str(source.get('NAME', folder)) +
                                  " (" + str(raw_file) + ")")
                if tried:
                    self.logger.warning("Preferred GFS source(s) missing for this cycle: " + ", ".join(tried))
                return source
            tried.append(str(source.get('NAME', raw_file)))
        raise ValueError("No GFS file for " + self.current_initial_date.strftime("%Y-%m-%d") +
                          " in any WW3.METEO.SOURCES entry (tried " + ", ".join(tried) + ").")

    def apply_gfs_source(self, source):
        """Writes the chosen source into every enabled PRE_PROCESSING .dat that uses it:
        Gfs2Me's INTERPOLATE_FROM / GFS_RESOLUTION, and the resolution part of
        Hdf5_to_ww3's HDF5_PREFIX (Gfs_0p25_WW3_Level1_) and SOURCE (Gfs_0p25) -
        those set the converter's input and output file names.
        """
        res = gfs_resolution_token(source['GFS_RESOLUTION'])
        for block in self.yaml.get('PRE_PROCESSING', {}).values():
            if not block.get('RUN') or not block.get('CONFIG_FILEPATH'):
                continue
            dat_path = Path(block['CONFIG_FILEPATH']).expanduser()
            with open(dat_path, encoding=DAT_ENCODING, newline="") as dat_file:
                original = dat_file.read()

            content = set_dat_keyword(original, "INTERPOLATE_FROM", str(source['INTERPOLATE_FROM']))
            content = set_dat_keyword(content, "GFS_RESOLUTION", str(source['GFS_RESOLUTION']))
            content = re.sub(r"(?m)^(HDF5_PREFIX\s*:[ \t]*Gfs_)\d+p\d+_", lambda m: m.group(1) + res + "_", content)
            content = re.sub(r"(?m)^(SOURCE\s*:[ \t]*Gfs_)\d+p\d+\b", lambda m: m.group(1) + res, content)

            if content != original:
                with open(dat_path, "w", encoding=DAT_ENCODING, newline="") as dat_file:
                    dat_file.write(content)
                self.logger.info("Set " + str(dat_path) + " to GFS source " + str(source.get('NAME', res)))

    def rewrite_shel_dates(self, nml_path):
        """Rewrites ww3_shel.nml's DOMAIN%START/%STOP and the OUTPUT_DATE_NML
        DATE%FIELD/POINT/RESTART/BOUNDARY start/stop entries to the current cycle's
        dates. Their stride (the middle of the three quoted values) is left alone,
        except DATE%RESTART's, which is set to the cycle length: WW3 writes no restart
        at the start time, so that yields exactly one restart001.ww3, valid at the
        cycle's end, whatever DAYS_PER_RUN is. Only active lines are touched - the
        "! ..." reference comments in the namelist header stay as they are.
        """
        start = self.current_initial_date.strftime("%Y%m%d %H%M%S")
        stop = self.current_final_date.strftime("%Y%m%d %H%M%S")
        cycle_seconds = str(int((self.current_final_date - self.current_initial_date).total_seconds()))

        with open(nml_path, encoding=DAT_ENCODING) as nml_file:
            content = nml_file.read()

        content = re.sub(r"(?m)^(\s*DOMAIN%START\s*=\s*)'[^']*'", lambda m: m.group(1) + "'" + start + "'", content)
        content = re.sub(r"(?m)^(\s*DOMAIN%STOP\s*=\s*)'[^']*'", lambda m: m.group(1) + "'" + stop + "'", content)

        for output_type in SHEL_OUTPUT_DATE_TYPES:
            pattern = re.compile(r"(?m)^(\s*" + re.escape(output_type) + r"\s*=\s*)'[^']*'(\s*)'([^']*)'(\s*)'[^']*'")
            stride = cycle_seconds if output_type == "DATE%RESTART" else None
            content = pattern.sub(
                lambda m, stride=stride: (m.group(1) + "'" + start + "'" + m.group(2) +
                                          "'" + (stride or m.group(3)) + "'" + m.group(4) + "'" + stop + "'"),
                content,
            )

        with open(nml_path, "w", encoding=DAT_ENCODING) as nml_file:
            nml_file.write(content)

        self.logger.info("Set " + str(nml_path) + " DOMAIN%START/%STOP and DATE%* outputs to " +
                          start + " / " + stop)

    def rewrite_ounf_dates(self, nml_path):
        """Set the extraction start and count for the current period.

        For a one-day period with hourly output, TIMECOUNT selects the 24
        records from 00:00 to 23:00. This keeps the record at the period boundary
        from creating a daily NetCDF file for the following day.
        """
        start = self.current_initial_date.strftime("%Y%m%d %H%M%S")

        with open(nml_path, encoding=DAT_ENCODING) as nml_file:
            content = nml_file.read()

        content = re.sub(r"(?m)^(\s*FIELD%TIMESTART\s*=\s*)'[^']*'", lambda m: m.group(1) + "'" + start + "'", content)
        message = "Set " + str(nml_path) + " FIELD%TIMESTART to " + start

        stride_match = re.search(r"(?m)^\s*FIELD%TIMESTRIDE\s*=\s*'(\d+)'", content)
        count_pattern = re.compile(r"(?m)^(\s*FIELD%TIMECOUNT\s*=\s*)'[^']*'")
        if stride_match and int(stride_match.group(1)) > 0 and count_pattern.search(content):
            cycle_seconds = int((self.current_final_date - self.current_initial_date).total_seconds())
            count = str(cycle_seconds // int(stride_match.group(1)))
            content = count_pattern.sub(lambda m: m.group(1) + "'" + count + "'", content)
            message += ", FIELD%TIMECOUNT to " + count

        with open(nml_path, "w", encoding=DAT_ENCODING) as nml_file:
            nml_file.write(content)

        self.logger.info(message)

    def run_step(self, image, data_path, step, grid_name=None):
        label = f"{grid_name} {step}" if grid_name else step
        log_path = self.step_log_path(step, grid_name)
        self.logger.info(f"Starting WW3 step: {label}")

        command = [step]
        if step in CLASSIC_STDIN_STEPS:
            command = ["sh", "-c", 'exec "$1" < "$1.inp"', "ww3-step", step]
        mpi = self.config.get('MPI', {})
        if self.mpi_enabled and step == "ww3_shel":
            processors = mpi.get('TOTAL_PROCESSORS')
            if not str(processors).isdigit() or int(processors) < 1:
                raise ValueError("WW3.MPI.TOTAL_PROCESSORS must be a positive integer.")
            launcher = str(mpi.get('EXE_PATH', "mpirun"))
            flag = "-n" if Path(launcher).name == "srun" else "-np"
            command = [launcher, flag, str(processors), *command]

        command = self.build_docker_command(image, data_path) + command
        try:
            result = self.run_executable(command, cwd=None, log_file=log_path, merge_stderr=True)
        except OSError as error:
            raise ValueError(f"Could not run WW3 step {label}: {error}") from error

        with log_path.open(errors="replace") as log:
            has_ww3_error = any(WW3_ERROR_PATTERN.search(line) for line in log)
        if result.returncode or has_ww3_error:
            raise ValueError(f"WW3 step {label} failed (exit code {result.returncode}). See {log_path}.")
        self.logger.info(f"WW3 step {label} completed successfully.")

    def step_log_path(self, step, grid_name=None):
        grid_prefix = f"{grid_name}_" if grid_name else ""
        return self.log_dir / f"WW3_{grid_prefix}{step}.log"

    @staticmethod
    def build_docker_command(image, data_path):
        cmd = ["docker", "run", "--rm"]
        if os.name == "posix":
            cmd += ["--user", f"{os.getuid()}:{os.getgid()}"]
        return cmd + ["-v", f"{data_path}:/data", "--workdir", "/data", image]
