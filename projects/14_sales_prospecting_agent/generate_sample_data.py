"""
Generates a fictional trade-show exhibitor list PDF for portfolio testing.

Everything here is invented -- a made-up expo, a made-up client (Brightline
Sensor Co., industrial vibration and temperature sensors) and made-up
company names spanning the industries its ideal customer profile might span
(manufacturing, food processing, water, mining, power, paper) -- not real
exhibitors from any real trade show.
"""

import csv
from pathlib import Path

import yaml
from fpdf import FPDF

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"

# Fictional, generic ideal-customer profile for an industrial-sensor maker --
# not any real company's actual ICP. Signal terms are standard plant-
# maintenance vocabulary (predictive maintenance, vibration analysis, SCADA,
# CMMS, ISO 55000) that real companies use in their own descriptions, so
# scoring against real search results has a real shot at working, not just
# against fictional exhibitor names.
SAMPLE_CLIENT_PROFILE = {
    "client_name": "Brightline Sensor Co.",
    "product_summary": (
        "Wireless vibration and temperature sensors with monitoring software, "
        "for predictive maintenance of plant equipment."
    ),
    "industries": [
        {
            "name": "Manufacturing & Food Processing",
            "fit_tier": "strong",
            "signals": [
                {"term": "predictive maintenance", "weight": 25},
                {"term": "vibration analysis", "weight": 20},
                {"term": "unplanned downtime", "weight": 15},
                {"term": "rotating equipment", "weight": 15},
            ],
        },
        {
            "name": "Water & Wastewater",
            "fit_tier": "strong",
            "signals": [
                {"term": "SCADA", "weight": 20},
                {"term": "condition monitoring", "weight": 15},
            ],
        },
        {
            "name": "Mining & Power Generation",
            "fit_tier": "medium",
            "signals": [
                {"term": "asset reliability", "weight": 15},
                {"term": "ISO 55000", "weight": 15},
            ],
        },
        {
            "name": "Pulp & Paper",
            "fit_tier": "medium",
            "signals": [
                {"term": "CMMS", "weight": 10},
            ],
        },
    ],
}

EXPO_TITLE = "Fictional Plant Automation & Reliability Expo 2026 -- Exhibitor List"

EXHIBITORS = [
    "Keystone Precision Machining",
    "Clearwater Treatment Systems",
    "Granary Line Food Equipment",
    "Quorvane Power Services",
    "Ironwood Mining Equipment",
    "Pinecrest Paper Machinery",
    "Northgate Pump and Compressor Works",
    "Lumetrica Packaging Automation",
    "Silver Creek Bottling Company",
    "Brevaxo Retail Displays",
    "Riverbend Water Solutions",
    "Harvest Valley Dairy Processing",
    "Redstone Steel Fabrication",
    "Meadowbrook Beverage Systems",
    "Quellmark Cold Storage",
    "Coldspring Wastewater Services",
    "Granite Peak Power Services",
    "Deep Hollow Mining Services",
    "Hilltop Hydraulics Supply",
    "Timberline Paper Products",
    "Prairie Wind Energy Services",
    "Brookfield Plastics Molding",
    "Oakridge Facility Services",
    "Sunrise Office Furniture Outlet",
    "Maple Street Software Group",
]


def write_exhibitor_list_pdf():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.multi_cell(0, 10, EXPO_TITLE)
    pdf.ln(4)
    pdf.set_font("Helvetica", "", 11)
    for i, name in enumerate(EXHIBITORS, start=1):
        pdf.cell(0, 8, f"{i}. {name}", new_x="LMARGIN", new_y="NEXT")
    out_path = DATA_DIR / "sample_expo_exhibitors.pdf"
    pdf.output(str(out_path))
    print(f"Wrote {out_path}")


# Only some real trade-show programs give every exhibitor a full write-up --
# confirmed against a real 27-page expo program, where 159 of roughly 300
# indexed exhibitors had a full name/description/website/booth profile and
# the rest were index-only. This fictional set mirrors that split: 21 of the
# 25 EXHIBITORS above get a profile (with a fictional city, so routing has
# something to work on), the other 4 stay index-only so a full pipeline run
# also exercises the "fall back to live web search" path. The index-only
# names are invented words on purpose, so a web search can't land on a real
# business and pull its details into the public demo.
#
# "Northgate Pump and Compressor Works" deliberately splits its description into
# a second block (rendered as a separate multi_cell call below) -- this
# mirrors a real layout variant found live (RENK Group, MDEX 2026 program)
# where the description sits in its own block rather than combined with the
# name, which extract_exhibitor_profiles._parse_column() must still catch
# as one entry, not two.
EXHIBITOR_PROFILES = [{'name': 'Keystone Precision Machining',
  'tagline': 'Precision CNC Manufacturer',
  'description': 'Keystone Precision Machining, based in Tulsa, Oklahoma, runs CNC production '
                 'lines with predictive maintenance and vibration analysis on spindle drives to '
                 'prevent unplanned downtime.',
  'website': 'https://www.keystoneprecision.example/',
  'booth': '3015'},
 {'name': 'Clearwater Treatment Systems',
  'tagline': 'Water and Wastewater Equipment',
  'description': 'Clearwater Treatment Systems of Mesa, Arizona builds SCADA-connected pumping '
                 'stations with condition monitoring and predictive maintenance to avoid unplanned '
                 'downtime at municipal water plants.',
  'website': 'https://www.clearwatertreatment.example/',
  'booth': '4021'},
 {'name': 'Granary Line Food Equipment',
  'tagline': 'Food Processing Lines',
  'description': 'Granary Line Food Equipment, based in Columbus, Ohio, makes processing lines for '
                 'food plants, focused on cutting unplanned downtime on rotating equipment.',
  'website': 'https://www.granaryline.example/',
  'booth': '5023'},
 {'name': 'Northgate Pump and Compressor Works',
  'tagline': '',
  'description': 'Northgate Pump and Compressor Works of Greenville, South Carolina supplies '
                 'industrial pumps with predictive maintenance kits and vibration analysis for '
                 'unplanned downtime on rotating equipment.',
  'description_extra': 'The company also offers CMMS integration for plant maintenance teams.',
  'website': 'https://www.northgatepump.example/',
  'booth': '6018'},
 {'name': 'Ironwood Mining Equipment',
  'tagline': 'Mining Conveyors and Crushers',
  'description': 'Ironwood Mining Equipment, based in Elko, Nevada, builds conveyor and crusher '
                 'systems under ISO 55000 asset management with asset reliability services.',
  'website': 'https://www.ironwoodmining.example/',
  'booth': '8013'},
 {'name': 'Pinecrest Paper Machinery',
  'tagline': 'Pulp and Paper Machinery',
  'description': 'Pinecrest Paper Machinery of Savannah, Georgia supplies paper machine rebuilds '
                 'and CMMS-ready maintenance programs for pulp and paper mills.',
  'website': 'https://www.pinecrestpaper.example/',
  'booth': '9008'},
 {'name': 'Riverbend Water Solutions',
  'tagline': 'Municipal Water Systems',
  'description': 'Riverbend Water Solutions, based in Tampa, Florida, runs SCADA upgrades, '
                 'condition monitoring and predictive maintenance programs that cut unplanned '
                 'downtime for water utilities.',
  'website': 'https://www.riverbendwater.example/',
  'booth': '3102'},
 {'name': 'Harvest Valley Dairy Processing',
  'tagline': 'Dairy Plant Operator',
  'description': 'Harvest Valley Dairy Processing of Madison, Wisconsin operates dairy plants '
                 'where unplanned downtime on rotating equipment is the biggest cost; it is adding '
                 'predictive maintenance and vibration analysis.',
  'website': 'https://www.harvestvalleydairy.example/',
  'booth': '3110'},
 {'name': 'Redstone Steel Fabrication',
  'tagline': 'Structural Steel Fabricator',
  'description': 'Redstone Steel Fabrication, based in Birmingham, Alabama, fabricates structural '
                 'steel and uses vibration analysis and predictive maintenance on its rotating '
                 'equipment.',
  'website': 'https://www.redstonesteel.example/',
  'booth': '3204'},
 {'name': 'Meadowbrook Beverage Systems',
  'tagline': 'Beverage Bottling Lines',
  'description': 'Meadowbrook Beverage Systems of San Antonio, Texas builds bottling lines and '
                 'offers predictive maintenance contracts with vibration analysis of rotating '
                 'equipment to cut unplanned downtime.',
  'website': 'https://www.meadowbrookbev.example/',
  'booth': '3212'},
 {'name': 'Coldspring Wastewater Services',
  'tagline': 'Wastewater Plant Services',
  'description': 'Coldspring Wastewater Services, based in Grand Rapids, Michigan, operates '
                 'wastewater plants for small towns on a shared SCADA network and tracks unplanned '
                 'downtime.',
  'website': 'https://www.coldspringww.example/',
  'booth': '4105'},
 {'name': 'Granite Peak Power Services',
  'tagline': 'Power Plant Maintenance',
  'description': 'Granite Peak Power Services of Albuquerque, New Mexico provides ISO 55000 asset '
                 'reliability programs with condition monitoring for gas turbine power plants.',
  'website': 'https://www.granitepeakpower.example/',
  'booth': '4117'},
 {'name': 'Deep Hollow Mining Services',
  'tagline': 'Underground Mining Contractor',
  'description': 'Deep Hollow Mining Services, based in Sudbury, Ontario, Canada, runs underground '
                 'mining operations certified to ISO 55000.',
  'website': 'https://www.deephollowmining.example/',
  'booth': '4123'},
 {'name': 'Timberline Paper Products',
  'tagline': 'Paper and Packaging',
  'description': 'Timberline Paper Products of Bangor, Maine makes packaging paper and tracks mill '
                 'maintenance in a CMMS.',
  'website': 'https://www.timberlinepaper.example/',
  'booth': '5108'},
 {'name': 'Prairie Wind Energy Services',
  'tagline': 'Wind Farm Services',
  'description': 'Prairie Wind Energy Services, based in Indianapolis, Indiana, maintains wind '
                 'farms with condition monitoring and ISO 55000 asset reliability reviews.',
  'website': 'https://www.prairiewindenergy.example/',
  'booth': '5114'},
 {'name': 'Brookfield Plastics Molding',
  'tagline': 'Injection Molding',
  'description': 'Brookfield Plastics Molding of Charlotte, North Carolina runs injection molding '
                 'presses and is starting a predictive maintenance pilot.',
  'website': 'https://www.brookfieldplastics.example/',
  'booth': '5121'},
 {'name': 'Sunrise Office Furniture Outlet',
  'tagline': 'Office Furniture Retail',
  'description': 'Sunrise Office Furniture Outlet, based in Boise, Idaho, sells desks and chairs '
                 'to small offices.',
  'website': 'https://www.sunriseoffice.example/',
  'booth': '6102'},
 {'name': 'Maple Street Software Group',
  'tagline': 'Business Software',
  'description': 'Maple Street Software Group of Denver, Colorado builds payroll software for '
                 'small businesses.',
  'website': 'https://www.maplestreetsoftware.example/',
  'booth': '6109'},
 {'name': 'Silver Creek Bottling Company',
  'tagline': 'Beverage Bottler',
  'description': 'Silver Creek Bottling Company of Phoenix, Arizona runs high-speed bottling lines '
                 'and wants predictive maintenance and vibration analysis on rotating equipment to '
                 'stop unplanned downtime.',
  'website': 'https://www.silvercreekbottling.example/',
  'booth': '6114'},
 {'name': 'Hilltop Hydraulics Supply',
  'tagline': 'Hydraulic Parts Distributor',
  'description': 'Hilltop Hydraulics Supply, based in Peoria, Illinois, distributes hydraulic '
                 'parts and offers condition monitoring add-ons that feed a customer CMMS.',
  'website': 'https://www.hilltophydraulics.example/',
  'booth': '6120'},
 {'name': 'Oakridge Facility Services',
  'tagline': 'Janitorial and Facility Services',
  'description': 'Oakridge Facility Services of Raleigh, North Carolina provides cleaning and '
                 'security staff for office buildings.',
  'website': 'https://www.oakridgefacility.example/',
  'booth': '6125'}]


def write_exhibitor_profiles_pdf():
    """Fictional analog of a real trade-show program's exhibitor-profile
    pages -- name, description, website, and booth per exhibitor, in the
    same block shape extract_exhibitor_profiles.py parses (name+description
    as one block or two, then a separate website+booth block)."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "", 11)

    for profile in EXHIBITOR_PROFILES:
        if pdf.get_y() > 235:  # don't split one exhibitor's blocks across a page break
            pdf.add_page()
        pdf.set_font("Helvetica", "", 11)
        name_block = profile["name"]
        if profile["tagline"]:
            name_block += "\n" + profile["tagline"]
        if "description_extra" not in profile:
            name_block += "\n" + profile["description"]
        pdf.multi_cell(0, 6, name_block, new_x="LMARGIN", new_y="NEXT")

        if "description_extra" in profile:
            pdf.multi_cell(
                0,
                6,
                profile["description"] + "\n" + profile["description_extra"],
                new_x="LMARGIN",
                new_y="NEXT",
            )

        pdf.multi_cell(
            0,
            6,
            f"{profile['website']}\nBooth {profile['booth']}",
            new_x="LMARGIN",
            new_y="NEXT",
        )
        pdf.ln(4)

    out_path = DATA_DIR / "sample_exhibitor_profiles.pdf"
    pdf.output(str(out_path))
    print(f"Wrote {out_path}")


def write_sample_client_profile():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    out_path = DATA_DIR / "sample_client_profile.yaml"
    with out_path.open("w") as f:
        yaml.safe_dump(SAMPLE_CLIENT_PROFILE, f, sort_keys=False)
    print(f"Wrote {out_path}")


# Fictional salespeople and territories -- coverage is semicolon-separated
# state abbreviations for a domestic row, or the sentinel "INTERNATIONAL"
# for the one international row. Never invent an assignment beyond what's
# in this file -- a state/country with no covering row here means "Needs
# Review", not a guessed salesperson.
TERRITORY_ROUTING_ROWS = [
    {
        "salesperson_name": "Jordan Reyes",
        "email": "jordan.reyes@brightlinesensor.example",
        "territory": "Southwest",
        "coverage": "TX;NM;AZ;OK",
    },
    {
        "salesperson_name": "Casey Kim",
        "email": "casey.kim@brightlinesensor.example",
        "territory": "Southeast",
        "coverage": "FL;GA;AL;SC;NC",
    },
    {
        "salesperson_name": "Riley Chen",
        "email": "riley.chen@brightlinesensor.example",
        "territory": "Midwest",
        "coverage": "OH;MI;IN;IL;WI",
    },
    {
        "salesperson_name": "Morgan Blake",
        "email": "morgan.blake@brightlinesensor.example",
        "territory": "International",
        "coverage": "INTERNATIONAL",
    },
]


def write_sample_territory_routing():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    out_path = DATA_DIR / "sample_territory_routing.csv"
    with out_path.open("w", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["salesperson_name", "email", "territory", "coverage"]
        )
        writer.writeheader()
        writer.writerows(TERRITORY_ROUTING_ROWS)
    print(f"Wrote {out_path}")


# Fictional past customers -- deliberately includes two names from the
# fictional EXHIBITORS list above (Keystone Precision Machining, Silver
# Creek Bottling Company) plus one name that isn't, so a full-pipeline demo (score
# every exhibitor, export, some flagged as existing customers) has a real
# mix of matches and non-matches to show.
EXISTING_CUSTOMERS = [
    "Keystone Precision Machining",
    "Silver Creek Bottling Company",
    "Westfield Conveyor Systems",
]


def write_sample_existing_customers():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    out_path = DATA_DIR / "sample_existing_customers.csv"
    with out_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["company_name"])
        writer.writeheader()
        writer.writerows({"company_name": name} for name in EXISTING_CUSTOMERS)
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    write_exhibitor_list_pdf()
    write_exhibitor_profiles_pdf()
    write_sample_client_profile()
    write_sample_territory_routing()
    write_sample_existing_customers()
