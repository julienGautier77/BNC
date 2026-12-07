# BNC
Bercley Nucleonics Gui

Interface to control via Bercley Nucleonics controler

Test with model 505 on win 10

## Requirements
*   python 3.x
*   Numpy
*   PyQt6
*   Pyvisa pin install pyvisa (https://pyvisa.readthedocs.io/en/latest/)
*   qdarkstyle (https://github.com/ColinDuquesnoy/QDarkStyleSheet.git)
    * pip install qdarkstyle. 
 
  
  ## Usages   
  appli=QApplication(sys.argv)
  
  tt=BNCBOX()
  
  tt.show()
  
  appli.exec()

## Configuration
`confBNC.ini` (delays, widths, channel names) is local to each PC and not tracked:
copy `confBNC.ini.example` to `confBNC.ini` on a new PC.

## Launch
Each PC uses a small local launcher (not in git), e.g. `BNC_Rosa.py`:
    BNCBOX(com='com3', relayChannel=1, name='Rosa')

Sans relais (ex. Dana) : `BNCBOX(com='com4', ipRelay=None, name='DanA')` — pas de connexion au relais, bouton 1 Hz désactivé (le passage à 1 Hz passe par le relais).
