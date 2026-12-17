"""CoT-Based diagnosis using only the current incident."""


def instruction():
    return (
        "Analyze the current incident step by step. Order the observations by time, "
        "follow dependencies, distinguish initiating faults from propagated symptoms, "
        "and test alternative explanations against the evidence. Use no historical "
        "cases. Return only the supported diagnosis and recovery checks."
    )
