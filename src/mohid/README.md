# Generalizing `change_model_dat` in the Abstract Class

`change_model_dat` can be generalized into the mohid abstract/base class because it represents shared behavior that is not specific to one concrete water model implementation. The method's core responsibility—locating or opening a model data file, updating the relevant configuration values, and saving the changes—depends on common project conventions rather than on a concrete class.

Moving the method to the abstract class gives every MOHID implementation a consistent interface and eliminates duplicated setup and file-handling logic. Subclasses can override only model-specific paths or values through abstract properties or small protected hooks. Keeping those differences configurable lets the base implementation handle the common workflow while each implementation supplies the details it requires.
