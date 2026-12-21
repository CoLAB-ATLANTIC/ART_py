import subprocess
# import mohid.util.file_modifier as file_modifier
import utils.file_modifier as file_modifier
import os
from pathlib import Path

# import mohid.util.constants as static
import utils.constants as static
import datetime
import time
# import mohid.util.mohid_utils as mohid_utils
import utils.mohid_utils as mohid_utils
from common.trigger import Trigger


PRE_PROCESSING_STRING = "Executing PRE Processing module: "


def run_block(logger, block, run_args, **kwargs):
    """
    Runs the program/script of a block and stops ART (ValueError -> error_routine) if it ends with an error,
    i.e. with an exit code different from 0, so that the next period is not run without its pre-processing.
    """
    #result = subprocess.run(run_args, capture_output=True, text=True)
    result = subprocess.run(run_args, **kwargs)
    if result.returncode != 0:
        logger.info(PRE_PROCESSING_STRING + "NOT SUCCESSFUL " + block + " (exit code " + str(result.returncode) + ")")
        raise ValueError(PRE_PROCESSING_STRING + block + " ended with exit code " + str(result.returncode))


def open_log(filename):
    status_stop = False
    f = open(filename, 'r')
    for line in f.readlines():
        if "NOT SUCCESSFULL" in line:
            status_stop = True
            return (status_stop)
    f.close()

def dat_date_change(file_path, logger, current_initial_date, current_final_date):
    print('aqui')
    file_modifier.modify_start_dat_date(file_path, file_modifier.date_to_mohid_date(current_initial_date), logger)
    file_modifier.modify_end_dat_date(file_path, file_modifier.date_to_mohid_date(current_final_date), logger)

def execute(yaml, logger, current_initial_date, current_final_date,repeat_index):
    
    for block in yaml['PRE_PROCESSING']:
        block_keys = yaml['PRE_PROCESSING'][block].keys()
        block_dict = yaml['PRE_PROCESSING'][block]

        if 'RUN' in block_keys and block_dict['RUN']:

            days_per_run = yaml['SIMULATION']['DAYS_PER_RUN']

            # Trigger logic execution per sub-tool
            trigger = Trigger.for_block(yaml, logger, block)
            trigger.check(repeat_index, current_initial_date)
            trigger.check_condition(current_initial_date, current_final_date)


            check_log=False
            if 'LOGFILE_CHECK' in block_keys and block_dict['LOGFILE_CHECK']:
                check_log=True
                filename_aux= str(block_dict['LOGFILE_CHECK'])
                filename_check= mohid_utils.create_file_name_with_date(filename_aux, current_initial_date, current_final_date)

            if 'DAT_DATE_CHANGE' in block_keys and block_dict['DAT_DATE_CHANGE']:
                dat_date_change(Path(block_dict['CONFIG_FILEPATH']), logger, current_initial_date, current_final_date)

            print('passing by')
            if 'FLAGS' in block_keys:
                flags = block_dict['FLAGS']
                run_options = {}
                if isinstance(flags, list):
                    run_array = [block_dict['EXE_PATH'], *map(str, flags)]
                    folder_of = block_dict.get('CONFIG_FILEPATH') or block_dict['EXE_PATH']
                    run_options['cwd'] = Path(folder_of).parent
                else:
                    run_array = [block_dict['EXE_PATH'], *flags.split(" "), block_dict['CONFIG_FILEPATH']]
                if 'OUTPUT_TO_FILE' in block_keys and block_dict['OUTPUT_TO_FILE']:
                    with open(block_dict['OUTPUT_FILEPATH'], 'w') as log:
                        run_block(logger, block, run_array, stdout=log, **run_options)
                        log.close()
                else:
                    trigger.write(current_initial_date, current_final_date, status="Running")
                    
                    logger.info(PRE_PROCESSING_STRING + block_dict['EXE_PATH'])
                    run_block(logger, block, run_array, **run_options)
                    
                    if check_log == True:
                        status_stop=open_log(filename_check)
                        if status_stop == True:
                            logger.info(PRE_PROCESSING_STRING + "NOT SUCCESSFULL " + block)
                            raise ValueError(PRE_PROCESSING_STRING + block + " NOT SUCCESSFUL (log file " + str(filename_check) + ")")
                        else:
                            trigger.write(current_initial_date, current_final_date, status="Finished")
                    else:
                        trigger.write(current_initial_date, current_final_date, status="Finished")
    
            else:
                if 'OUTPUT_TO_FILE' in block_keys and block_dict['OUTPUT_TO_FILE']:
                    with open(block_dict['OUTPUT_FILEPATH'], 'w') as log:
                        trigger.write(current_initial_date, current_final_date, status="Running")
                        logger.info(PRE_PROCESSING_STRING + block_dict['EXE_PATH'])
                        run_block(logger, block, block_dict['EXE_PATH'], stdout=log, cwd=os.path.dirname(block_dict['EXE_PATH']))
                        log.close()

                    if check_log == True:
                        status_stop=open_log(filename_check)
                        if status_stop == True:
                            logger.info(PRE_PROCESSING_STRING + "NOT SUCCESSFULL " + block)
                            raise ValueError(PRE_PROCESSING_STRING + block + " NOT SUCCESSFUL (log file " + str(filename_check) + ")")
                        else:
                            trigger.write(current_initial_date, current_final_date, status="Finished")
                    else:
                        trigger.write(current_initial_date, current_final_date, status="Finished")
                else:
                    # trigger for running status before executing the sub-tool
                    trigger.write(current_initial_date, current_final_date, status="Running")

                    logger.info(PRE_PROCESSING_STRING + block_dict['EXE_PATH'])
                    run_block(logger, block, block_dict['EXE_PATH'], cwd=os.path.dirname(block_dict['EXE_PATH']))
                    
                    if check_log == True:
                        status_stop=open_log(filename_check)
                        if status_stop == True:
                            logger.info(PRE_PROCESSING_STRING + "NOT SUCCESSFULL " + block)
                            raise ValueError(PRE_PROCESSING_STRING + block + " NOT SUCCESSFUL (log file " + str(filename_check) + ")")
                        else:
                            trigger.write(current_initial_date, current_final_date, status="Finished")
                    else:
                        # trigger for running status after executing the sub-tool
                        trigger.write(current_initial_date, current_final_date, status="Finished")                    
    return
