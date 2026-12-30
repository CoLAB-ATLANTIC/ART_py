"""Format dates and update parameters in MOHID data files."""

import re
from .constants import MIDNIGHT_DATE_FORMAT

DAT_ENCODING = "latin-1"

def date_to_midnight_date(date):
    """
    Return a date string with the time set to midnight (as required by MOHID).

    Set the time fields to midnight regardless of the input time.

    Parameters
    ----------
    date : datetime.date or datetime.datetime
        Calendar date to format.

    Returns
    -------
    str
        Date in the format 'YYYY MM DD 0 0 0'.    
    """

    return date.strftime(MIDNIGHT_DATE_FORMAT)

def modify_line(file, parameter, new_value, logger):
    """
    Update a parameter in a data file.

    Replace every line beginning with the specified parameter.
    Append a new entry if no line matches.

    Parameters
    ----------
    file : pathlib.Path
        Path to the Latin-1 encoded data file.
    parameter : str
        Parameter name used as a regular expression at the start of
        each line and written literally in the replacement line.
    new_value : str
        Replacement parameter value.
    logger : logging.Logger
        Logger used to record the change.

    Returns
    -------
    None

    Raises
    ------
    re.error
        If the parameter produces an invalid regular expression.
    OSError
        If the file cannot be read or written.
    UnicodeEncodeError
        If the updated text cannot be encoded in Latin-1.
    """

    changed = False
    text = file.read_text(encoding=DAT_ENCODING)
    lines = text.split("\n")
    for i in range(0, len(lines)):
        if re.search("^" + parameter, lines[i]):
            changed = True
            lines[i] = '{0:30}{1}'.format(parameter, ": " + new_value)
    if changed:
        logger.info("Modifying " + file.__str__() + " START value to " + new_value)
    else:
        logger.info("Missing " + parameter + " value in " + file.__str__())
        logger.info("Adding " + parameter + " VALUE to " + file.__str__() + " : " + new_value)
        lines.append('{0:30}{1}'.format(parameter, ": " + new_value))
    text = "\n".join(lines)
    file.write_text(text, encoding=DAT_ENCODING)

def modify_end_dat_date(file, new_value, logger):
    """Set the simulation end date in a data file.

    Replace every line beginning with END.
    Append a new entry if no line matches.

    Parameters
    ----------
    file : pathlib.Path
        Path to the Latin-1 encoded data file.
    new_value : str
        Simulation end date in midnight format.
    logger : logging.Logger
        Logger used to record the change.

    Returns
    -------
    None

    Raises
    ------
    OSError
        If the file cannot be read or written.
    UnicodeEncodeError
        If the updated text cannot be encoded in Latin-1.
    """    
    modify_line(file, "END", new_value, logger)

def modify_start_dat_date(file, new_value, logger):
    """
    Set the simulation start date in a MOHID data file.
 
    Replace every line beginning with START.
    Append a new entry if no line matches.

    Parameters
    ----------
    file : pathlib.Path
        Path to the Latin-1 encoded data file.
    new_value : str
        Simulation start date in MOHID format.
    logger : logging.Logger
        Logger used to record the change.

    Returns
    -------
    None

    Raises
    ------
    OSError
        If the file cannot be read or written.
    UnicodeEncodeError
        If the updated text cannot be encoded in Latin-1.
    """    
    modify_line(file, "START", new_value, logger)
