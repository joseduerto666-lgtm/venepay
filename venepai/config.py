import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_FILENAME = os.environ.get('DB_FILENAME', 'pagos_vzla.db')
DB_PATH = os.path.join(BASE_DIR, DB_FILENAME)
SECRET_KEY = os.environ.get('SECRET_KEY', 'aK5oI2_t_eccNVOJT3jfheuOv7873xyMmZ05j0FBU34')
