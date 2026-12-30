import datetime
import glob
import multiprocessing
import os.path
import re
import subprocess
from pathlib import Path
from shutil import copy

import utils.file_modifier as file_modifier
import utils.folder_utils as folder_utils
import utils.mohid_utils as mohid_utils
from common.model_base import ModelBase


MOHID_SUCCESS_MESSAGES = ['Program Mohid Water successfully terminated',
                          'Program Mohid Land successfully terminated']
DDC_SUCCESS_MESSAGES = ["Program MohidDDC successfully terminated"]
DEFAULT_DDC_EXE = "DomainDecompositionConsolidation.exe"


class MohidWater(ModelBase):
    """ MOHID Water model. The simulation dates and the pre-processing / simulation / post-processing cycle are
    handled by ModelBase; this class only runs MOHID Water for the current period: it updates the Model_1.dat
    files, gathers the restart files, runs MOHID (serial, OpenMP or MPI + DDC) and backs up the results.
    """

    def __init__(self, art):
        super().__init__(art, "MOHID_WATER")
        self.config = self.yaml['MOHID_WATER']

    def run_model(self, model: dict = None):
        main_path = Path(self.config['MAIN_PATH'])
        folder_utils.create_mohid_folder_structure(self.yaml, model)
        self.change_model_dat(model, main_path)
        self.gather_boundary_conditions(model, main_path)
        self.gather_restart_files(model, main_path)

        tree_path = self.config['TREE_PATH']
        exe_path = Path(self.config['EXE_PATH'])
        output_file_name = self.yaml['ART']['LOG']['FOLDER_PATH'] + "/MOHID_RUN_" + self.current_initial_date.strftime("%Y-%m-%d") + ".log"

        self.run_executable(exe_path, os.path.dirname(tree_path), output_file_name)
        # self._verify_log(output_file_name, MOHID_SUCCESS_MESSAGES, "MOHID RUN")

        # if self.mpi_enabled and self.run_consolidation_enabled:
        #     self.run_ddc()

        # # Bypass of the consolidation: only the .fin files are consolidated to be able to continue the run
        # if not self.run_consolidation_enabled:
        #     self.backup_decomposedfiles()

        # self.backup_simulation()
    @property
    def run_consolidation_enabled(self) -> bool:
        """ MohidDDC is run after every MPI run unless RUN_MOHID_CONSOLIDATION is 0. """
        if self.mpi_enabled:
            return self.config['MPI'].get('RUN_MOHID_CONSOLIDATION', 1)
        return True

    def _ddc_exe(self):
        if self.mpi_enabled:
            return self.config['MPI'].get('MOHID_CONSOLIDATION_EXE', DEFAULT_DDC_EXE)
        return DEFAULT_DDC_EXE

    def _date_folder_format(self):
        return self.config.get('filename', "%Y-%m-%d")

    def _verify_log(self, log_file, messages, program):
        # MOHID always writes these strings in the last lines of the logs. We use it to verify that run was successful
        if not mohid_utils.verify_run(log_file, messages):
            self.logger.info(f"{program} NOT SUCCESSFUL")
            raise ValueError(f"{program} NOT SUCCESSFUL")
        self.logger.info(f"{program} successful")

    def count_consolidation_files(self):
        """Count distinct outputs per model, ignoring duplicate MPI subdomain prefixes."""
        main_path = Path(self.config['MAIN_PATH'])
        total_files = 0
        for model in self.config['MODELS'].values():
            results_path = main_path / model['PATH'] / "res"
            files_to_consolidate = set()
            for filedec in results_path.glob("MPI*DecomposedFiles.dat"):
                with open(filedec, "r") as file:
                    for line in file:
                        if line.strip():
                            files_to_consolidate.add(re.sub(r"^MPI_\d+_", "", os.path.basename(line.strip())))
            self.logger.info(f"Model {model['NAME']}: {len(files_to_consolidate)} files to consolidate")
            total_files += len(files_to_consolidate)
        return total_files

    def available_processors(self):
        """Use SLURM's task allocation, process CPU affinity, or the machine CPU count."""
        if os.environ.get('SLURM_NTASKS', "").isdigit():
            return max(1, int(os.environ['SLURM_NTASKS']))
        if hasattr(os, "sched_getaffinity"):
            return max(1, len(os.sched_getaffinity(0)))
        return max(1, os.cpu_count() or 1)

    def run_ddc(self):
        """Consolidate all models, optionally using MPI with one process per distinct output,
        limited by MOHID_CONSOLIDATION_MAX_PROCESSORS or the available processors.
        """
        self.logger.info("Starting MOHID_DDC")
        tree_path = self.config['TREE_PATH']
        exe_path = Path(self.config['EXE_PATH'])

        ddc_output_folder = Path(tree_path + "/DomainDecomposition_Logs/")
        if not os.path.isdir(ddc_output_folder):
            os.makedirs(ddc_output_folder)

        ddc_output_filename = ddc_output_folder / (
                "DomainDecomposition_" + self.current_initial_date.strftime("%Y-%m-%d") + ".log")
        mohid_ddc_path = Path(tree_path) / self._ddc_exe()
        mpi_config = self.config.get('MPI', {})
        if mpi_config.get('MOHID_CONSOLIDATION_MPI', False):
            if 'MOHID_CONSOLIDATION_MAX_PROCESSORS' in mpi_config:
                max_processors = int(mpi_config['MOHID_CONSOLIDATION_MAX_PROCESSORS'])
                if max_processors < 1:
                    raise ValueError("MOHID_CONSOLIDATION_MAX_PROCESSORS must be at least 1.")
            else:
                max_processors = self.available_processors()
            n_files = self.count_consolidation_files()
            n_processors = min(max(1, n_files), max_processors)
            launcher = str(mpi_config.get('EXE_PATH', "mpiexec"))
            processors_flag = "-n" if os.path.basename(launcher) == "srun" else "-np"
            command = [launcher, processors_flag, str(n_processors), str(mohid_ddc_path)]
            self.logger.info(f"Starting MOHID_DDC MPI with {n_processors} processors for {n_files} files")
        else:
            command = [str(mohid_ddc_path), str(exe_path)]

        self.logger.info("MOHID_DDC command: " + " ".join(command))
        with open(ddc_output_filename, "w+") as mohid_ddc_output_log:
            result = subprocess.run(command, cwd=os.path.dirname(tree_path), stdout=mohid_ddc_output_log,
                                    stderr=subprocess.STDOUT)

        if result.returncode != 0:
            raise ValueError(f"MohidDDC NOT SUCCESSFUL (exit code {result.returncode}). See {ddc_output_filename}")

        self._verify_log(ddc_output_filename, DDC_SUCCESS_MESSAGES, "MohidDDC")

    @staticmethod
    def _filter_lines(file_path, patterns):
        with open(file_path, "r") as file:
            return "".join(line for line in file.readlines() if any(re.search(p, line) for p in patterns))

    def backup_decomposedfiles(self):
        """ Consolidation bypass: MPI*DecomposedFiles.dat are reduced to their .fin entries so MohidDDC only
        consolidates the restart files (needed to continue the run). Afterwards they are reduced to their .hdf5
        entries. The original file is kept as MPI*DecomposedFiles.datx.
        """
        main_path = Path(self.config['MAIN_PATH'])
        decomposed_files = []

        for model in self.config['MODELS'].keys():
            results_path = main_path / Path(self.config['MODELS'][model]["PATH"] + "res/")
            mpi_decomp_files = glob.glob(str(results_path) + r"/MPI*DecomposedFiles.dat")

            if len(mpi_decomp_files) > 0:
                self.logger.info("Backup of MPI*DecomposedFiles.dat")

            for filedec in mpi_decomp_files:
                file_backup = filedec + "x"
                copy(filedec, file_backup)
                with open(filedec, "w") as filedat:
                    filedat.write(self._filter_lines(file_backup, [".fin", ".fin5"]))
                decomposed_files.append(filedec)

        # DDC reads the whole Tree.dat: every model must be filtered before it runs.
        try:
            self.run_ddc()
        except Exception:
            for filedec in decomposed_files:
                copy(filedec + "x", filedec)
            raise

        # The .fin files were already consolidated for the continuation, only the results remain
        for filedec in decomposed_files:
            with open(filedec, "w") as filedat:
                filedat.write(self._filter_lines(filedec + "x", [".hdf5", ".hdf"]))

    # This function is a candidate to be in the base abstract class.
    def change_model_dat(self, model, main_path: Path):
        """ MOHID needs the file Model_1.dat to be changed, especially START and END times. This function changes
        that file in each iteration to update START and END and other parameters that can be defined in the yaml.
        """
        self.logger.info(f"Creating new model file for model: {model['NAME']}")
        path = (main_path / model['PATH'] / "data/").expanduser()
        if not os.path.isdir(path):
            self.logger.info("Path for model folder does not exist.")
            self.logger.info("Check path parameters in the yaml file. Exiting ART.")
            raise ValueError("Path for model folder does not exist.")

        file_path = Path(path, "Model_1.dat")
        if not file_path.is_file():
            raise ValueError(f"File {file_path} does not exist.")

        start = file_modifier.date_to_midnight_date(self.current_initial_date)
        end = file_modifier.date_to_midnight_date(self.current_final_date)
        file_modifier.modify_start_dat_date(file_path, start, self.logger)
        self.logger.info(f"Changed START of {file_path} to {start}")
        file_modifier.modify_end_dat_date(file_path, end, self.logger)
        self.logger.info(f"Changed END of {file_path} to {end}")
        file_modifier.modify_line(file_path, "DT", str(model['DT']), self.logger)

        if self.openmp_enabled:
            if 'TOTAL_PROCESSORS' in self.config['OPENMP']:
                num_omp_processors = self.config['OPENMP']['TOTAL_PROCESSORS']
            else:
                self.logger.info("NUM_PROCESSORS not defined. model will use max threads available")
                num_omp_processors = multiprocessing.cpu_count()
            file_modifier.modify_line(file_path, "OPENMP_NUM_THREADS", str(num_omp_processors), self.logger)

        for key, value in model.get('mohidwater.dat', {}).items():
            file_modifier.modify_line(file_path, key, value, self.logger)

    def gather_restart_files(self, model: dict, main_path: Path) -> None:
        """
        Copy archived MOHID restart files into the model's res directory.

        Look for a run starting one day before the current start date
        and spanning DAYS_PER_RUN days. If its restart directory is
        missing, log the location and return without creating res.

        For each .fin or .fin5 file, keep the prefix before the first
        underscore and append _0 and the original extension. For example,
        Hydrodynamic_1.fin5 becomes Hydrodynamic_0.fin5. Existing files
        with the same destination name are overwritten.

        Parameters
        ----------
        model : dict
            Model configuration containing NAME, STORAGE_PATH for
            archived runs and PATH for the model directory.
        main_path : pathlib.Path
            Project root against which the model's PATH is resolved.

        Returns
        -------
        None

        Raises
        ------
        KeyError
            If a required model or simulation setting is missing.
        OSError
            If the res directory cannot be created or a restart file
            cannot be copied.
        """
        self.logger.info(f"Gathering restart files for {model['NAME']}")
        date_format = self._date_folder_format()
        days_per_run = self.yaml["SIMULATION"]["DAYS_PER_RUN"]
        start = self.current_initial_date - datetime.timedelta(days=1)
        end = start + datetime.timedelta(days=days_per_run)
        period = f"{start:{date_format}}_{end:{date_format}}"
        archive = Path(model["STORAGE_PATH"]) / "Restart" / period

        if not archive.is_dir():
            self.logger.info(f"Restart folder {archive} does not exist.")
            return

        self.logger.info(f"Gathering restart files from {archive}")
        destination = main_path / model["PATH"] / "res"
        destination.mkdir(parents=True, exist_ok=True)

        for pattern in ("*.fin", "*.fin5"):
            for source in archive.glob(pattern):
                if source.name.startswith(".") or not source.is_file():
                    continue

                prefix = source.name.partition("_")[0]
                target = destination / f"{prefix}_0{source.suffix}"
                self.logger.info(f"Copying restart file {source} to {target}")
                copy(source, target)

    def gather_boundary_conditions(self, model: dict, main_path: Path) -> None:
        """
        Copy open boundary condition files for each enabled OBC entry.

        Parent backups use a fixed end date. Otherwise, shift both dates
        backward together and select the source folder using SUBFOLDERS.
        Mode 0 reads directly from WORK_PATH and renames files to NAME.
        Modes 1 to 3 add year, month and day directories in sequence.
        Modes 0 to 3 expand date placeholders in filenames. Mode 4 uses
        a start_end directory and literal filenames, as do parent backups.
        Skip missing files. Earlier matches overwrite later ones.

        Parameters
        ----------
        model : dict
            Model configuration with optional OBC entries. Set
            HAS_SOLUTION_FROM_FILE on the model to use parent backups.
        main_path : pathlib.Path
            Model root containing the GeneralData directory.

        Returns
        -------
        None

        Raises
        ------
        ValueError
            If an enabled entry lacks NAME or a search requires a
            missing WORK_PATH, or if SUBFOLDERS is outside 0 to 4.
        KeyError
            If a required simulation setting or file list is missing.
        OSError
            If the destination cannot be created or a file cannot be
            copied.
        """
        boundary_root = (
            main_path / "GeneralData" / "BoundaryConditions" / "Hydrodynamics"
        )
        for key, obc in model.get("OBC", {}).items():
            if not obc.get("ENABLE"):
                continue

            self.logger.info(
                f"Gathering boundary conditions for {model['NAME']}"
            )
            days_per_run = self.yaml["SIMULATION"]["DAYS_PER_RUN"]
            lookback_days = obc["SIMULATED_DAYS"] - days_per_run
            if "NAME" not in obc:
                raise ValueError("NAME Keyword in OBC level must be defined.")
            if lookback_days < 0:
                continue
            if "WORK_PATH" not in obc:
                message = (
                    "WORK_PATH keyword must be defined inside "
                    f"OBC model: {key}"
                )
                self.logger.error(message)
                raise ValueError(message)

            from_parent = model.get("HAS_SOLUTION_FROM_FILE", False)
            if not from_parent and "SUBFOLDERS" not in obc:
                continue

            mode = 4 if from_parent else obc["SUBFOLDERS"]
            if not isinstance(mode, int) or not 0 <= mode <= 4:
                raise ValueError(f"SUBFOLDERS must be 0 to 4 for {key}")

            work_path = Path(obc["WORK_PATH"])
            destination = boundary_root / obc["NAME"]
            date_format = obc.get("DATE_FORMAT", "%Y-%m-%d")
            file_type = obc.get("FILE_TYPE", "hdf5")

            for days_back in range(lookback_days + 1):
                start = self.current_initial_date - datetime.timedelta(
                    days=days_back
                )
                end_offset = lookback_days if from_parent else days_back
                end = self.current_final_date - datetime.timedelta(
                    days=end_offset
                )
                if mode == 4:
                    period = f"{start:{date_format}}_{end:{date_format}}"
                    folder = work_path / period
                else:
                    parts = (start.year, start.month, start.day)
                    folder = work_path.joinpath(*map(str, parts[:mode]))

                self.logger.info(f"Searching for OBC files in {folder}")
                for name in obc["FILES"]:
                    if mode != 4:
                        name = mohid_utils.create_file_name_with_date(
                            name, start, end
                        )
                    source_file = folder / f"{name}.{file_type}"
                    if not source_file.is_file():
                        continue

                    target_name = obc["NAME"] if mode == 0 else name
                    target_file = destination / f"{target_name}.{file_type}"
                    destination.mkdir(parents=True, exist_ok=True)
                    copy(source_file, target_file)
                    self.logger.info(
                        f"Copied OBC from {source_file} to {target_file}"
                    )

    @staticmethod
    def _backup_hdf_name(file_name):
        """ Hydrodynamic_1_Surface.hdf5 becomes Hydrodynamic_Surface.hdf5 and Hydrodynamic_1.hdf5 becomes
        Hydrodynamic.hdf5.
        """
        name_array = file_name.split("_")
        if len(name_array) > 2:
            return name_array[0] + "_" + name_array[2]
        return name_array[0] + "." + name_array[-1].split(".")[1]

    def backup_simulation(self):
        """ Backs up all the results located in the res/ folder of every model to its STORAGE_PATH: restart files to
        Restart/, consolidated .hdf5 files to Results_HDF/ (ignoring the non consolidated "MPI_" ones, only the ones
        in RESULTS_LIST when given) and the time series to Results_TimeSeries/. When the consolidation is bypassed the
        MPI decomposed files and the Tree.dat are copied to Results_MPI/ instead of the .hdf5 files.
        """
        date_format = self._date_folder_format()
        initial_date = self.current_initial_date.strftime(date_format)
        final_date = (self.current_initial_date +
                      datetime.timedelta(self.yaml['SIMULATION']['DAYS_PER_RUN'])).strftime(date_format)
        date_path = initial_date + "_" + final_date + "/"

        main_path = Path(self.config['MAIN_PATH'])
        self.logger.info(f"Simulation Results Initial Date: {initial_date}")
        self.logger.info(f"Simulation Results Final Date: {final_date}")

        for model_name, model in self.config['MODELS'].items():
            results_path = main_path / Path(model["PATH"] + "res/")
            generic_path = Path(model['STORAGE_PATH'])

            # ------------  .fin files -------------------------------------------
            if not model.get('HAS_SOLUTION_FROM_FILE'):
                fin_files = glob.glob(str(results_path) + r"/*_1.fin5") + glob.glob(str(results_path) + r"/*_1.fin")
                fin_files = [file for file in fin_files if not os.path.split(file)[1].startswith("MPI")]
                folder_utils.copy_files(fin_files, generic_path / "Restart/" / date_path, "Backup Simulation Fin_files",
                                        self.logger)

            if self.run_consolidation_enabled:
                self._backup_hdf_files(model, results_path, generic_path / "Results_HDF/" / date_path)
            else:
                self._backup_mpi_files(results_path, generic_path / "Results_MPI/" / date_path / "res/")

            # ---------------  Time series-------------------------------------
            folder_utils.copy_files(glob.glob(str(results_path) + r"/Run1/*.*"),
                                    generic_path / "Results_TimeSeries/" / date_path,
                                    "Backup Simulation TimeSerie Files", self.logger)

    def _backup_hdf_files(self, model, results_path, results_storage):
        hdf5_files = [file for file in glob.glob(str(results_path) + r"/*.hdf5")
                      if not os.path.split(file)[1].startswith("MPI")]
        if len(hdf5_files) == 0:
            return
        if not os.path.isdir(results_storage):
            os.makedirs(results_storage)

        for file in hdf5_files:
            file_name = os.path.split(file)[1]
            # if RESULTS_LIST is given, only those result files are backed up. Defaults to all of them
            if 'RESULTS_LIST' in model and file_name not in model['RESULTS_LIST']:
                continue
            file_destination = results_storage / self._backup_hdf_name(file_name)
            self.logger.info(f"Backup Simulation HDF Files: Copying {file} to {file_destination}")
            copy(file, file_destination)

    def _backup_mpi_files(self, results_path, results_mpi_storage):
        mpi_files = glob.glob(str(results_path) + r"/MPI*")
        if len(mpi_files) == 0:
            return
        if not os.path.isdir(results_mpi_storage):
            os.makedirs(results_mpi_storage)

        for file in mpi_files:
            file_destination = results_mpi_storage / os.path.split(file)[1]
            try:
                copy(file, file_destination)
                self.logger.info(f"Backup MPI decomposed Files: Copying {file} to {file_destination}")
            except IOError:
                self.logger.error("Backup MPI decomposed Files NOT SUCCESSFUL")
                raise ValueError("Backup MPI decomposed Files NOT SUCCESSFUL")

        file_destination = results_mpi_storage / "Tree.dat"
        try:
            copy(Path(self.config['TREE_PATH'] + r"/Tree.dat"), file_destination)
            self.logger.info(f"Tree File: Copying to {file_destination}")
        except IOError:
            self.logger.error("Error copying the Tree File")
            raise ValueError("Error copying the Tree File")
