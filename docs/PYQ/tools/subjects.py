"""Subject-specific syllabus terms and printed examination patterns."""

SUBJECTS = {
    "Physics": {
        "code": "042", "prefix": "55", "id": "phys",
        "contents": ["leph1ps.pdf", "leph2ps.pdf"],
        "chapters": [
            ("Electric Charges and Fields", [
                "coulomb", "gauss", "electric flux", "electric field", "electric dipole",
                "point charge", "charged sphere", "charge density", "two charges",
                "spherical conducting shell", "electrostatic force",
            ]),
            ("Electrostatic Potential and Capacitance", [
                "capacit", "dielectric", "equipotential", "potential energy",
                "electrostatic potential", "potential due", "parallel plate",
            ]),
            ("Current Electricity", [
                "resistivity", "resistance", "resistor", "ohm", "kirchhoff", "wheatstone",
                "potentiometer", "drift", "internal resistance", "emf of the cell",
                "electric current", "metre bridge", "meter bridge", "mobility",
                "conductivity", "current density", "current flowing", "current flows",
                "current of", "steady current", "resistivities", "potential drop", "electric bulb",
            ]),
            ("Moving Charges and Magnetism", [
                "biot", "ampere", "galvanometer", "cyclotron", "lorentz",
                "magnetic force", "moving charge", "current carrying", "current-carrying",
                "magnetic field", "solenoid", "toroid", "circular coil", "parallel wires",
                "beams of electrons and protons",
            ]),
            ("Magnetism and Matter", [
                "diamagnet", "paramagnet", "ferromagnet", "magnetisation", "magnetization",
                "magnetic susceptibility", "magnetic material", "bar magnet",
                "magnetic dipole", "magnetic moment", "hysteresis", "susceptibility",
                "magnetic permeability",
            ]),
            ("Electromagnetic Induction", [
                "lenz", "faraday", "induced emf", "induced current", "inductance",
                "magnetic flux", "motional emf", "self-induct", "mutual induct",
                "eddy current", "induction", "distance between the coils",
            ]),
            ("Alternating Current", [
                "alternating", "transformer", "impedance", "reactance", "lcr",
                "rms", "r.m.s", "power factor", "resonance", "ac circuit", "a.c.",
            ]),
            ("Electromagnetic Waves", [
                "electromagnetic wave", "displacement current", "microwave", "infrared",
                "ultraviolet", "x-ray", "x ray", "gamma ray", "electromagnetic spectrum",
            ]),
            ("Ray Optics and Optical Instruments", [
                "lens", "mirror", "prism", "refractive index", "refraction",
                "total internal reflection", "microscope", "telescope",
                "optical fibre", "optical fiber", "critical angle", "spherical glass",
                "refracted ray", "reflected ray", "speed and wavelength", "refracting surface",
                "monochromatic light propagating",
            ]),
            ("Wave Optics", [
                "huygen", "diffraction", "interference", "young", "fringe",
                "coherent", "polarisation", "polarization", "wavefront", "double slit",
                "wave picture",
            ]),
            ("Dual Nature of Radiation and Matter", [
                "photoelectric", "photoelectron", "work function", "stopping potential",
                "de broglie", "matter wave", "threshold frequency", "photon", "de-broglie",
                "wavelength associated", "wavelength of the waves associated",
                "emission of electrons", "irradiated",
            ]),
            ("Atoms", [
                "bohr", "hydrogen atom", "hydrogen spectrum", "hydrogen spectra",
                "balmer", "lyman", "paschen", "rydberg", "rutherford",
                "energy level", "atomic spectra", "electron orbit", "ground state",
                "closest approach",
            ]),
            ("Nuclei", [
                "nucle", "binding energy", "mass defect", "radioactiv", "half-life",
                "half life", "fission", "fusion", "decay constant", "isotope",
            ]),
            ("Semiconductor Electronics: Materials, Devices and Simple Circuits", [
                "semiconductor", "diode", "rectifier", "junction", "depletion",
                "energy band", "doping", "p-type", "n-type", "zener", "transistor",
                "logic gate", "forward bias", "reverse bias", "holes", "silicon", "forbidden band",
            ]),
        ],
    },
    "Maths": {
        "code": "041", "prefix": "65", "id": "math",
        "contents": ["lemh1ps.pdf", "lemh2ps.pdf"],
        "chapters": [
            ("Relations and Functions", [
                "relation", "one-one", "one one", "onto", "biject", "surject",
                "inject", "reflexive", "symmetric relation", "transitive", "invertible function",
            ]),
            ("Inverse Trigonometric Functions", [
                "principal value", "inverse trigonometric", "sin-1", "cos-1", "tan-1",
                "cot-1", "sec-1", "cosec-1", "arcsin", "arccos", "arctan",
            ]),
            ("Matrices", [
                "matrix", "matrices", "skew-symmetric", "skew symmetric", "transpose",
                "scalar matrix", "row-matrix", "column-matrix",
            ]),
            ("Determinants", [
                "determinant", "cofactor", "minor", "adjoint", "adj a", "adj(a)",
                "system of linear equations", "cramer", "area of the triangle", "area of a triangle",
                "vertices of", "vertices are",
            ]),
            ("Continuity and Differentiability", [
                "differentiab", "differentiat", "continuity", "continuous", "derivative",
                "with respect to", "chain rule", "second order derivative", "logarithmic",
            ]),
            ("Application of Derivatives", [
                "increasing", "decreasing", "maxim", "minim", "rate of change",
                "rate of increase", "rate of decrease", "tangent", "normal to",
                "growing", "greatest", "least value", "rolle", "mean value theorem",
            ]),
            ("Integrals", [
                "integral", "integrate", "integration", " dx", "dt", "antiderivative",
                "partial fraction", "∫", "primitive",
            ]),
            ("Application of Integrals", [
                "area bounded", "area enclosed", "area of the region", "area under",
                "bounded by", "region enclosed", "region bounded",
            ]),
            ("Differential Equations", [
                "differential equation", "general solution", "particular solution",
                "order and degree", "degree and order", "integrating factor", "dy/dx",
            ]),
            ("Vector Algebra", [
                "vector", "scalar product", "cross product", "dot product", "unit vector",
                "parallelogram", "projection", "collinear", "position vector",
                "^i", "^j", "^k", "a.b", "axb", "a x b", "i+j",
            ]),
            ("Three Dimensional Geometry", [
                "skew line", "shortest distance", "direction cosine", "direction ratio",
                "cartesian equation", "vector equation", "two lines", "line passing",
                "line joining", "equation of a plane", "equation of the plane",
                "distance between the lines", "three dimensional", "3-dimensional",
                "plane", "coplanar", "coordinate axes", "co-ordinate axes",
                "point on the line", "transmission wires",
            ]),
            ("Linear Programming", [
                "linear programming", "feasible", "objective function", "constraints",
                "corner point", "graphically", "lpp",
            ]),
            ("Probability", [
                "probability", "random variable", "bayes", "binomial", "event",
                "distribution", "bag", "dice", "die is", "coin", "cards", "conditional",
                "p(a", "p(b",
            ]),
        ],
    },
}


def exam_pattern(subject, year):
    if subject == "Maths":
        if year == 2022:
            return [(1, 6, 2, "A", "very_short_answer"),
                    (7, 10, 3, "B", "short_answer"),
                    (11, 14, 4, "C", "long_answer")]
        return [(1, 20, 1, "A", "mcq"),
                (21, 25, 2, "B", "very_short_answer"),
                (26, 31, 3, "C", "short_answer"),
                (32, 35, 5, "D", "long_answer"),
                (36, 38, 4, "E", "case_based")]
    if year == 2022:
        return [(1, 3, 2, "A", "very_short_answer"),
                (4, 11, 3, "B", "short_answer"),
                (12, 12, 5, "C", "case_based")]
    if year == 2023:
        return [(1, 18, 1, "A", "mcq"),
                (19, 25, 2, "B", "very_short_answer"),
                (26, 30, 3, "C", "short_answer"),
                (31, 32, 4, "D", "case_based"),
                (33, 35, 5, "E", "long_answer")]
    return [(1, 16, 1, "A", "mcq"),
            (17, 21, 2, "B", "very_short_answer"),
            (22, 28, 3, "C", "short_answer"),
            (29, 30, 4, "D", "case_based"),
            (31, 33, 5, "E", "long_answer")]
