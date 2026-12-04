from dataclasses import replace
from permit_packets.jurisdictions.general import make_city
PLANO = make_city(*('plano-tx', 'Plano', 'TX', 'NEC', 'Texas licensed electrical contractors or homestead owners.', 'https://www.plano.gov/692/Building-Inspections', 'Fees follow the Plano Building Inspections schedule.', '2023 NEC', 'EV charger installations require a residential electrical permit.', 'Meter-main upgrades require Oncor or CoServ coordination.', (-96.8631, 32.9863, -96.5996, 33.1097), (-96.6989, 33.0198), 'Plano Building Inspections', '(972) 941-7140', 'buildinginspections@plano.gov', 'https://buildinginspections.plano.gov/', 'Plano Building Inspections Portal', 'Submit PDF plans via the Plano online permitting system.', 99, 'https://ashrae-meteo.info/v3.0/index.php?wmo=722580', 'Oncor / CoServ', 'Oncor', 'Plano enforces the 2023 National Electrical Code with NCTCOG regional amendments.'))

# Verified from evidence/verified/ by tools/import_evidence.py.
PLANO = replace(
    PLANO,
    owner_may_file=True,
    who_may_pull="Private residence; contractor working under the homeowner’s permit must meet state requirements for license registration.",
)
