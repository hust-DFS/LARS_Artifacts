"""LARS Table 1 (p. 2) and section 5.1 (p. 8) of the supplied manuscript.

These are membership rules, not an inferred dependency graph. A symptom in one
layer does not establish a fault in that layer. Figure 7 uses all nine layers
for reconsideration after the evidence conflict check.
"""

LAYERS: dict[str, dict] = {
    "S1": {
        "name": "data access protocols and integration",
        "components": {
            "C1": "File-access protocols",
            "C2": "Content-addressed access protocol",
            "C3": "Object-access protocols",
            "C4": "Block-access protocols",
            "C5": "Volume attachment and access services",
            "C6": "Client-side access modules",
            "C7": "Transfer protocol",
            "C8": "Orchestration storage drivers",
        },
    },
    "S2": {
        "name": "system software and functions",
        "components": {
            "C9": "Cluster management and control service",
            "C10": "Cluster-monitoring service",
            "C11": "Cluster coordination and high availability",
            "C12": "Maintenance and deployment tooling",
            "C13": "Name resolution service",
        },
    },
    "S3": {
        "name": "data and metadata management",
        "components": {
            "C14": "Metadata service",
            "C15": "File storage service",
            "C16": "Object storage service",
            "C17": "Block storage service",
        },
    },
    "S4": {
        "name": "storage space management",
        "components": {
            "C18": "Storage engine and persistence layer",
            "C19": "Data placement and capacity management",
            "C20": "Storage-node data services",
        },
    },
    "S5": {
        "name": "storage device driver",
        "components": {
            "C21": "Storage-controller driver–firmware stack",
            "C22": "Storage-device firmware",
            "C23": "Host storage I/O drivers",
            "C24": "Host platform and management firmware",
        },
    },
    "H1": {
        "name": "storage hardware",
        "components": {
            "C25": "HDD",
            "C26": "NVMe SSD",
            "C27": "SATA SSD",
        },
    },
    "H2": {
        "name": "compute hardware",
        "components": {"C28": "DRAM", "C29": "CPU"},
    },
    "H3": {
        "name": "network hardware",
        "components": {"C30": "NIC", "C31": "Optical transceiver"},
    },
    "H4": {
        "name": "other hardware",
        "components": {
            "C32": "Baseboard Management Controller",
            "C33": "System board",
            "C34": "Drive backplane",
            "C35": "Cooling fan",
        },
    },
}

COMPONENT_TO_LAYER: dict[str, str] = {
    component: layer
    for layer, description in LAYERS.items()
    for component in description["components"]
}
LFHI: set[str] = {"C7", "C23", "C28", "C29", "C31", "C33", "C35"}
