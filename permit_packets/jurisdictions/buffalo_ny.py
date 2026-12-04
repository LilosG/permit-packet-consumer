from dataclasses import replace
from permit_packets.jurisdictions.general import make_city
BUFFALO = make_city(*('buffalo-ny', 'Buffalo', 'NY', 'NEC', 'Licensed electrical contractors.', 'https://www.buffalony.gov/355/Permits-Inspections', 'Fees are assessed according to the Buffalo city fee schedule.', '2017 NEC (NYS Uniform Code)', 'An electrical permit is required for residential EV charger circuits.', 'Coordinate meter-main combo approvals with National Grid.', (-78.9126, 42.826, -78.7952, 42.9663), (-78.8784, 42.8864), 'Buffalo Permit & Inspection', '(716) 851-4291', 'info@buffalony.gov', 'https://www.buffalony.gov/', 'Buffalo Permitting', 'Apply online or via email with the Department of Permit & Inspection Services.', 85, 'https://ashrae-meteo.info/v3.0/index.php?wmo=725280', 'National Grid', 'National Grid', 'Buffalo enforces the 2020 Residential Code of New York State (2017 NEC base).'))

# Verified from evidence/verified/ by tools/import_evidence.py.
BUFFALO = replace(
    BUFFALO,
    owner_may_file=True,
    who_may_pull="Owner-occupant of a one- or two-family dwelling; must prove personal qualification to the Chief Electrical Inspector.",
)
