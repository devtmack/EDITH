"""Photo geolocation for EDITH.

metadata.py reads what the file says about itself (EXIF, GPS, XMP, IPTC).
agent.py asks Claude to read the picture and check its guesses against
open map data. scoring.py keeps the stated confidence honest.
"""
