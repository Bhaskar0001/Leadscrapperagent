"""Configuration for the 5 target North Indian states, cities, categories, and free sources."""

from __future__ import annotations

TARGET_STATES = {
    "UP": {
        "name": "Uttar Pradesh",
        "board": "UPMSP",
        "cities": {
            "Lucknow": (26.8467, 80.9462, 12000),
            "Noida": (28.5355, 77.3910, 10000),
            "Ghaziabad": (28.6692, 77.4538, 10000),
            "Kanpur": (26.4499, 80.3319, 12000),
            "Agra": (27.1767, 78.0081, 10000),
            "Varanasi": (25.3176, 82.9739, 10000),
            "Prayagraj": (25.4358, 81.8463, 10000),
            "Meerut": (28.9845, 77.7064, 10000),
            "Bareilly": (28.3670, 79.4304, 10000),
            "Aligarh": (27.8974, 78.0880, 9000),
            "Gorakhpur": (26.7606, 83.3732, 10000),
            "Moradabad": (28.8386, 78.7733, 9000),
            "Mathura": (27.4924, 77.6737, 9000),
            "Jhansi": (25.4484, 78.5685, 9000),
            "Saharanpur": (29.9680, 77.5552, 9000),
            "Greater Noida": (28.4744, 77.5040, 10000),
        },
    },
    "UK": {
        "name": "Uttarakhand",
        "board": "UBSE / UK Board",
        "cities": {
            "Dehradun": (30.3165, 78.0322, 11000),
            "Haridwar": (29.9457, 78.1642, 10000),
            "Haldwani": (29.2183, 79.5130, 9000),
            "Rishikesh": (30.0869, 78.2676, 8000),
            "Roorkee": (29.8543, 77.8880, 8000),
            "Rudrapur": (28.9875, 79.4141, 8000),
            "Nainital": (29.3919, 79.4542, 7000),
            "Kashipur": (29.2104, 78.9619, 8000),
        },
    },
    "HP": {
        "name": "Himachal Pradesh",
        "board": "HPBOSE",
        "cities": {
            "Shimla": (31.1048, 77.1734, 9000),
            "Dharamshala": (32.2190, 76.3234, 9000),
            "Solan": (30.9045, 77.0967, 8000),
            "Mandi": (31.7087, 76.9320, 8000),
            "Una": (31.4685, 76.2708, 8000),
            "Hamirpur": (31.6862, 76.5213, 7000),
            "Baddi": (30.9578, 76.7914, 8000),
            "Kullu": (31.9579, 77.1095, 8000),
            "Palampur": (32.1109, 76.5363, 7000),
        },
    },
    "HR": {
        "name": "Haryana",
        "board": "HBSE",
        "cities": {
            "Gurugram": (28.4595, 77.0266, 11000),
            "Faridabad": (28.4089, 77.3178, 10000),
            "Panipat": (29.3909, 76.9635, 9000),
            "Ambala": (30.3782, 76.7767, 9000),
            "Karnal": (29.6857, 76.9905, 9000),
            "Rohtak": (28.8955, 76.6066, 9000),
            "Hisar": (29.1492, 75.7217, 9000),
            "Sonipat": (28.9931, 77.0151, 9000),
            "Panchkula": (30.6942, 76.8606, 9000),
            "Kurukshetra": (29.9695, 76.8783, 8000),
            "Yamunanagar": (30.1290, 77.2674, 8000),
            "Rewari": (28.1970, 76.6191, 8000),
        },
    },
    "PB": {
        "name": "Punjab",
        "board": "PSEB",
        "cities": {
            "Ludhiana": (30.9010, 75.8573, 12000),
            "Amritsar": (31.6340, 74.8723, 11000),
            "Jalandhar": (31.3260, 75.5762, 10000),
            "Patiala": (30.3398, 76.3869, 10000),
            "Mohali": (30.7046, 76.7179, 10000),
            "Bathinda": (30.2110, 74.9455, 9000),
            "Hoshiarpur": (31.5143, 75.9115, 8000),
            "Pathankot": (32.2643, 75.6421, 8000),
            "Phagwara": (31.2240, 75.7708, 8000),
            "Moga": (30.8165, 75.1717, 8000),
        },
    },
}

STATE_ALIASES = {
    "up": "UP",
    "u.p.": "UP",
    "uttar pradesh": "UP",
    "uk": "UK",
    "u.k.": "UK",
    "uttarakhand": "UK",
    "uttaranchal": "UK",
    "hp": "HP",
    "h.p.": "HP",
    "himachal": "HP",
    "himachal pradesh": "HP",
    "hr": "HR",
    "haryana": "HR",
    "pb": "PB",
    "punjab": "PB",
}

CATEGORIES = {
    "school": {
        "label": "Schools (Labs, Robotics & ERP)",
        "track": "school",
        "description": "K-12 schools, CBSE/ICSE/State board, international & senior secondary schools",
        "osm_filters": [
            '["amenity"="school"]',
        ],
        "places_query": "private school CBSE ICSE",
    },
    "coaching": {
        "label": "Offline Coaching & Tuition",
        "track": "business",
        "description": "Coaching institutes, NEET/JEE/UPSC/SSC/IELTS academies, tuition classes",
        "osm_filters": [
            '["amenity"="training"]',
            '["amenity"="prep_school"]',
            '["amenity"="language_school"]',
            '["office"="educational_institution"]',
            '["amenity"="tuition"]',
        ],
        "places_query": "coaching institute tuition center",
    },
    "gym": {
        "label": "Gyms, Fitness & Yoga",
        "track": "business",
        "description": "Gyms, fitness clubs, crossfit & yoga studios",
        "osm_filters": [
            '["leisure"="fitness_centre"]',
            '["sport"="yoga"]',
            '["sport"="fitness"]',
        ],
        "places_query": "gym fitness center yoga studio",
    },
    "clinic": {
        "label": "Clinics, Diagnostics & Hospitals",
        "track": "business",
        "description": "Clinics, dental centers, diagnostic labs & small hospitals",
        "osm_filters": [
            '["amenity"="clinic"]',
            '["amenity"="dentist"]',
            '["healthcare"="laboratory"]',
            '["healthcare"="clinic"]',
        ],
        "places_query": "clinic diagnostic lab dental hospital",
    },
    "office_factory": {
        "label": "Small Offices, Factories & Warehouses",
        "track": "business",
        "description": "Small companies, factories, warehouses & industrial units (staff attendance)",
        "osm_filters": [
            '["office"~"company|it|accountant|architect|consulting|logistics"]',
            '["industrial"]',
            '["building"="warehouse"]',
        ],
        "places_query": "factory warehouse company office",
    },
    "salon_retail": {
        "label": "Salons, Spas & Retail Shops",
        "track": "business",
        "description": "Salons, spas, clothing, electronics, supermarkets & retail stores",
        "osm_filters": [
            '["shop"~"hairdresser|beauty|clothes|electronics|supermarket|furniture|hardware|jewellery|mobile_phone"]',
        ],
        "places_query": "salon spa retail store showroom",
    },
    "hotel_pg": {
        "label": "Hotels, PGs & Hostels",
        "track": "business",
        "description": "Hotels, guest houses, paying guests & hostels",
        "osm_filters": [
            '["tourism"~"hotel|guest_house|hostel"]',
        ],
        "places_query": "hotel guest house PG hostel",
    },
}

DEFAULT_OVERPASS_MIRRORS = [
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]

SOCIAL_OR_DIRECTORY_DOMAINS = {
    "facebook.com",
    "www.facebook.com",
    "m.facebook.com",
    "instagram.com",
    "www.instagram.com",
    "youtube.com",
    "www.youtube.com",
    "youtu.be",
    "twitter.com",
    "x.com",
    "linkedin.com",
    "www.linkedin.com",
    "justdial.com",
    "www.justdial.com",
    "indiamart.com",
    "www.indiamart.com",
    "sulekha.com",
    "www.sulekha.com",
    "shiksha.com",
    "www.shiksha.com",
    "collegedunia.com",
    "www.collegedunia.com",
    "careers360.com",
    "www.careers360.com",
    "urbanpro.com",
    "www.urbanpro.com",
    "edustoke.com",
    "www.edustoke.com",
    "schoolmykids.com",
    "www.schoolmykids.com",
    "uniapply.com",
    "www.uniapply.com",
    "wa.me",
    "api.whatsapp.com",
    "bit.ly",
    "linktr.ee",
    "sites.google.com",
    "goo.gl",
    "maps.app.goo.gl",
    "maps.google.com",
    "wikipedia.org",
    "en.wikipedia.org",
}

DISPOSABLE_EMAIL_DOMAINS = {
    "mailinator.com",
    "tempmail.com",
    "temp-mail.org",
    "guerrillamail.com",
    "guerrillamail.net",
    "10minutemail.com",
    "yopmail.com",
    "throwaway.email",
    "trashmail.com",
    "sharklasers.com",
    "getnada.com",
    "maildrop.cc",
    "fakeinbox.com",
    "dispostable.com",
    "example.com",
    "example.org",
    "test.com",
    "email.com",
    "yourdomain.com",
    "domain.com",
    "sentry.io",
    "wixpress.com",
}

# Sync community disposable-email-domains list (MIT) automatically when installed
try:
    from disposable_email_domains import blocklist as _COMMUNITY_DISPOSABLE
    DISPOSABLE_EMAIL_DOMAINS = set(DISPOSABLE_EMAIL_DOMAINS) | set(_COMMUNITY_DISPOSABLE)
except Exception:
    pass

USER_AGENT = (
    "LeadEngineOS/1.0 (+local open-source business research tool; polite crawl rate)"
)
