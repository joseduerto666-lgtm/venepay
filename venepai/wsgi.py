import os
import sys

# Añade el directorio del proyecto al path para que Flask pueda importar app.py.
project_home = os.path.dirname(os.path.abspath(__file__))
if project_home not in sys.path:
    sys.path.insert(0, project_home)

from app import app as application
