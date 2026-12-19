"""PDF to InDesign (IDML) converter - Streamlit edition."""
from .about import APP_NAME, AUTHOR, VERSION
from .convert import ConversionOptions, ConversionResult, convert_pdf

__all__ = ["ConversionOptions", "ConversionResult", "convert_pdf", "APP_NAME", "AUTHOR", "VERSION"]
__version__ = VERSION
__author__ = AUTHOR
