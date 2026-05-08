PROYECTO RODILLA BIOFEEDBACK - VERSION PLATFORMIO

ESTRUCTURA
- platformio.ini                 -> configuracion de PlatformIO
- src/main.cpp                   -> firmware para Arduino Mega / ATmega2560
- interfaz_rodilla.py            -> interfaz Python en PC
- requirements.txt               -> dependencias Python

REQUISITOS DE HARDWARE
- Arduino Mega 2560
- EMG acondicionado a 0-5V conectado a A0
- MPU6050 muslo en direccion 0x68 (AD0 a GND)
- MPU6050 tibia en direccion 0x69 (AD0 a 5V)
- GND comun entre sensores y Mega

NOTA IMPORTANTE
La interfaz Python es la misma. Solo cambia la forma de compilar/cargar el firmware.

COMO ABRIR EL PROYECTO EN PLATFORMIO
1. Abre VS Code.
2. Instala la extension PlatformIO IDE.
3. Abre la carpeta proyecto_rodilla_platformio.
4. Revisa platformio.ini.
5. Compila con Build.
6. Sube el firmware con Upload.
7. Abre el monitor serial si quieres revisar la trama.

COMANDOS UTILES EN TERMINAL
Compilar:
  pio run

Subir al Mega:
  pio run --target upload

Monitor serial:
  pio device monitor -b 115200

SI EL PUERTO NO SALE AUTOMATICO
Edita platformio.ini y descomenta:
  upload_port = COMx    (Windows)
  monitor_port = COMx
O en Linux:
  upload_port = /dev/ttyACM0
  monitor_port = /dev/ttyACM0

COMO EJECUTAR LA INTERFAZ PYTHON
1. Instala Python 3.
2. Instala dependencias:
   pip install -r requirements.txt
3. Ejecuta:
   python interfaz_rodilla.py

FLUJO DE USO
1. Conecta el Arduino Mega.
2. Carga src/main.cpp con PlatformIO.
3. Ejecuta la interfaz en Python.
4. Selecciona el puerto COM correspondiente.
5. Pulsa conectar.
6. Pulsa calibrar con la pierna en posicion inicial.
7. Inicia sesion.

OBSERVACIONES TECNICAS
- El EMG no debe entrar directo desde electrodos al Mega. Debe pasar por una etapa de acondicionamiento.
- El ADC del Mega es de 10 bits y trabaja tipicamente entre 0 y 5V.
- Si el angulo sale invertido o raro, ajusta la formula en computeSegmentPitchDeg() segun la orientacion fisica real del sensor.
- Si hay mucho ruido, puedes bajar el PRINT_INTERVAL_MS o mejorar el filtrado.

SI QUIERES MEJORARLO DESPUES
- Añadir guardado en SQLite ademas de CSV
- Añadir filtro complementario con giroscopio del MPU6050
- Añadir deteccion automatica de repeticiones
- Añadir pantalla de resumen clinico por sesion
