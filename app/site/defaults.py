"""Starting content for everything editable in /admin → Website.

Each document is plain JSON. The site uses the saved version from the database when there is one, and these
defaults otherwise ("Reset to original" in /admin goes back to these).
"""
from app import plans as plan_defaults
from app.site import content
from app.site.content import WP


_PLAN_IMAGES = {
    "essence": WP + "2025/04/Laundry-For-Your-Family_ESSENCE_Tier.webp",
    "elevate": WP + "2025/04/Laundry-For-Your-Family_ELEVATE_Tier-1.webp",
    "eclat": WP + "2025/04/LAVE_Monthly-Linen-Refresh_ECLAT.webp",
}


def _link(link) -> dict:
    return {"label": link[0], "href": link[1]} if isinstance(link, tuple) else {"label": link, "href": ""}


def menus() -> dict:
    return {"sections": [
        {"key": s.key, "title": s.title, "path": s.path, "hero": s.hero,
         "subnav": [{"title": n.title, "columns": [
             {"title": c.title, "image": c.image, "links": [_link(l) for l in c.links]} for c in n.columns]}
             for n in s.subnav]}
        for s in content.SECTIONS]}


def plans() -> dict:
    return {
        "plans": [{
            "code": p["code"], "name": p["name"], "tier": p["tier"], "price_pence": p["price_pence"],
            "annual_pence": p["annual_pence"], "tagline": p["tagline"], "builds_on": p["builds_on"] or "",
            "sections": [{"title": t, "items": items} for t, items in p["sections"]],
            "headline": list(p["headline"]),
            "image": _PLAN_IMAGES[p["code"]],
        } for p in plan_defaults.PLANS],
        "compare": [{"group": g, "rows": [{"label": label, "values": list(values)} for label, values in rows]}
                    for g, rows in plan_defaults.COMPARE],
        "extras": plan_defaults.EXTRAS,
    }


def home() -> dict:
    return {
        "apothecary": {"title": "The Apothecary", "link_text": "Explore our fabric care formulas", "href": "/apothecary/",
                       "image": WP + "2025/08/LAVE_London_Fabricare_Detergents.avif"},
        "atelier": {"title": "The Atelier", "link_text": "Explore our fabric care service", "href": "/atelier/",
                    "image": WP + "2025/12/LAVEAFRI-AtelierBannerr-2-scaled.webp"},
    }


def footer() -> dict:
    return {
        "welcome_heading": "Welcome to LAVE, your Textile Care Atelier",
        "welcome_text": "LAVE is a technology-enabled **Textile Care Atelier** that cares for, manages and extends the life "
                        "of wardrobes, home and business textiles.",
        "values_heading": f"{content.SLOGAN}. {content.TAGLINE}.",
        "values_text": "Intentional care for the **people** and **textiles** you love.",
        "links": [{"label": label, "href": href} for label, href in content.FOOTER["links"]],
        "social": [{"name": name, "url": url} for name, url, _icon in content.FOOTER["social"]],
    }


def _card(label, href, image):
    return {"label": label, "href": href, "image": image}


def atelier() -> dict:
    return {
        "heading": "Welcome to LAVE Atelier",
        "lead": "Explore how LAVE cares for your wardrobe, home and business textiles.",
        "text": "You invest in quality. You choose garments with intention. Your textiles deserve care shaped by the same "
                "values. At LAVE, we extend the life of what you treasure, from heirloom silks to everyday essentials, with "
                "expert cleaning, bespoke formulations, restoration and climate-conscious storage.",
        "clean": {"eyebrow": "Clean", "heading": "Laundry for your wardrobe, home & business",
                  "text": "Your fabrics deserve more than ordinary cleaning. We care for personal clothing, home textiles and "
                          "business needs with expertise designed for London's climate, protecting quality, comfort and what you cherish.",
                  "cards": [
                      _card("Women", "/atelier/clean/women/", WP + "2025/08/LAVE_London_Fabricare_DryCleaning_Women.avif"),
                      _card("Men", "/atelier/clean/men/", WP + "2025/08/LAVE_Dry-Cleaning-For-Your-Family_MAN.webp"),
                      _card("Children", "/atelier/clean/children/", WP + "2025/05/LAVE_GIRL_Fabric_Care.avif"),
                      _card("Pets", "/atelier/clean/pets/", WP + "2025/05/LAVE_PETS_Fabric_Care.avif")]},
        "booking": {"eyebrow": "How to book with LAVE", "heading": "Your LAVE journey starts here",
                    "text": "Choose a one-hour or Saver collection window or, as a member, drop off at a LAVE atelier. We text "
                            "you when the driver is close, tag and itemise every piece, and show you the price before we charge.",
                    "button": "Book a collection", "image": WP + "2024/11/LAVE_Dashboard_her.webp"},
        "refresh": {"eyebrow": "LAVE Refresh", "heading": "Laundry service that fits your life",
                    "text": "Your busy life demands easy care. We refresh everything, from clothing and gym wear to bedding and "
                            "towels, on your schedule: one-off, weekly, monthly or custom.",
                    "cards": [
                        _card("Ironing", "/atelier/clean/#homes", WP + "2025/12/LAVE_Atelier_Refresh_Ironing.avif"),
                        _card("Towels", "/atelier/clean/bedding/", WP + "2026/01/LAVE_Atelier_Towel_Refresh.webp"),
                        _card("Bedding", "/atelier/clean/bedding/", WP + "2025/12/LAVE_Atelier_Beddings.avif"),
                        _card("Pillows", "/atelier/clean/bedding/", WP + "2025/12/LAVE_Atelier_Refresh_Pillows.avif"),
                        _card("Duvets", "/atelier/clean/bedding/", WP + "2025/12/LAVE_Atelier_Refresh_Duvet.avif")]},
        "press": {"eyebrow": "Press Refresh", "heading": "Premium pressing",
                  "text": "Press Refresh is our premium pressing service. It keeps your wardrobe presentation-ready, extends the "
                          "life of your favourite pieces and gives you back precious time.",
                  "button": "Book pressing", "image": WP + "2026/01/LAVE-Atelier-Ironing-Service-scaled.avif"},
        "monthly": {"eyebrow": "Monthly Refresh", "heading": "Laundry and dry cleaning for your family",
                    "text": "A monthly wash, dry and fold service that keeps garments and home textiles fresh, cared for and "
                            "ready for life's moments."},
        "move": {"eyebrow": "Move Refresh", "heading": "Complete textile care for home transitions",
                 "text": "Professional fabric care for home moves. We collect, deep clean and refresh all your household "
                         "textiles, from bedding and curtains to upholstery, and deliver them fresh to your new address.",
                 "button": "Learn more", "image": WP + "2024/07/LAVE_Fabricare_Service_Bedroom.webp"},
        "business": {"eyebrow": "For business", "heading": "Textile care for the places people gather",
                     "text": "Linen, uniforms and soft furnishings for wellness studios, offices, fashion houses, hotels, "
                             "restaurants and clinics, on a schedule that fits your operation.",
                     "cards": [
                         _card("Wellness", "/atelier/clean/wellness/", WP + "2025/05/LAVE_WELLNESS_Fabric_Care.avif"),
                         _card("Corporates", "/atelier/clean/corporates/", WP + "2025/08/LAVE-Business-Dry-Cleaning-Office-Workers.avif"),
                         _card("Fashion", "/atelier/vault/fashion/", WP + "2025/08/LAVE-Business-Dry-Cleaning-Fashion.avif"),
                         _card("Hotels", "/atelier/clean/hospitality/", WP + "2025/05/LAVE_Hotels_Fabric_Care.avif"),
                         _card("Eateries", "/atelier/clean/hospitality/", WP + "2025/05/LAVE_Resturants_Eateries_Fabric_Care.avif"),
                         _card("Healthcare", "/atelier/clean/healthcare/", WP + "2025/08/LAVE-Business-Dry-Cleaning-healthcare.avif")]},
        "collections": {
            "women": "Coats, blazers, dresses and shirts, cleaned and hand-finished with the care each fabric needs.",
            "men": "Tailoring, shirts and outerwear, cleaned and pressed to keep their shape.",
            "children": "Gentle care for babywear, school uniforms and occasion outfits.",
            "pets": "Coats, beds and blankets for the animals in your home.",
        },
    }


def apothecary() -> dict:
    return {
        "heading": "The LAVE Apothecary",
        "lead": "Bespoke formulations to care better for your wardrobe, home and business textiles at home.",
        "text": "Beautifully fragranced detergents, treatments and tools, formulated by the atelier for the care of fine fabrics.",
        "groups": {
            "wash": "Detergents, conditioners and soaps in LAVE's signature scents.",
            "treat": "Lift stains, refresh fabrics and protect them between washes.",
            "edit": "Tools to maintain, store and mend your textiles.",
            "equip": "Considered essentials for the laundry room.",
        },
        "waitlist_heading": "Join the waitlist",
        "waitlist_text": "Be the first to know when we launch our fabric care solutions: beautifully fragranced detergents for "
                         "your home laundry and a specialist dry cleaning service.",
    }


def membership() -> dict:
    # Plan values: what the allowance would cost at the prices Essence members pay (£16 an extra bag, £15 a month a
    # storage box, £4.95 a one-hour window leg), at full use. Elevate: 2 bags £32 + a box £15 + one-hour windows on
    # about 4.3 weekly collections, both ways, £43 = about £90. Éclat: 4 bags £64 + 2 boxes £30 + windows on about
    # 5.3 collections £53 = about £145.
    return {
        "eyebrow": "LAVE Membership",
        "heading": "Your wardrobe, looked after",
        "text": "A fixed collection day, laundry, repairs and seasonal storage, handled every month, with experiences "
                "that go beyond the wardrobe.",
        "hero_button": "Choose your membership",
        "plans_eyebrow": "Three ways to belong",
        "plans_heading": "Choose your membership",
        "featured_plan": "elevate",
        "featured_label": "Our recommendation",
        "plan_values": {
            "essence": "A £16 laundry bag every month, with Saver collection and return at no charge.",
            "elevate": "Up to about £90 of care a month at Essence prices: 2 bags, a storage box and one-hour "
                       "windows, before your repair and wardrobe visits.",
            "eclat": "Up to about £145 of care a month at Essence prices: 4 bags, 2 storage boxes and one-hour "
                     "windows, before bedding, 2 repairs and in-home handover.",
        },
        "steps_eyebrow": "How it works",
        "steps_heading": "A month with LAVE",
        "steps": [
            {"title": "A day that's yours",
             "text": "Your neighbourhood has a fixed collection day, so care runs on a schedule, not a to-do list. "
                     "Book a one-hour window when you'd like us at a set time.",
             "image": WP + "2025/05/LAVE_HOME_Fabric_Care.avif"},
            {"title": "In expert hands",
             "text": "Laundry is washed, dried and folded. Dry cleaning, repairs and alterations go to specialist "
                     "partners chosen for that work.",
             "image": WP + "2025/12/LAVE_Atelier_Refresh_Ironing.avif"},
            {"title": "Back, ready to wear",
             "text": "Everything comes back on a LAVE route day, folded or on hangers, ready to put away.",
             "image": WP + "2026/01/LAVE_Atelier_Towel_Refresh.webp"},
            {"title": "Every piece remembered",
             "text": "Each garment gets a care record in your account: what was done to it, and when.",
             "image": WP + "2024/11/LAVE_Dashboard_her.webp"},
        ],
        "experiences_heading": "Beyond the wardrobe",
        "experiences_text": "LAVE Strides group runs now, with LAVEYoga, Founders Lab and LAVE Family visits coming soon.",
        "experiences": [
            {"title": "LAVE Strides", "text": "Monthly group runs with other members.", "status": "Now on",
             "image": WP + "2025/08/LAVE-Business-Dry-Cleaning-Fashion.avif", "href": "/memberships/access/upcoming-events/"},
            {"title": "LAVEYoga", "text": "Monthly sessions for Elevate and Éclat members, with family sessions for Éclat.",
             "status": "Coming soon", "image": WP + "2025/05/LAVE_WELLNESS_Fabric_Care.avif", "href": "/memberships/#compare"},
            {"title": "Founders Lab", "text": "Quarterly evenings for founders and professionals.", "status": "Coming soon",
             "image": WP + "2025/08/LAVE_Dry-Cleaning-For-Your-Family_MAN.webp", "href": "/memberships/#compare"},
            {"title": "LAVE Family", "text": "City visits for children, such as a tour of Parliament.", "status": "Coming soon",
             "image": WP + "2025/05/LAVE_GIRL_Fabric_Care.avif", "href": "/memberships/#eclat"},
        ],
        "promise_heading": "The LAVE promise",
        "promise": [
            {"title": "Your founding price, kept", "text": "Founding members keep their founding price for as long as they stay."},
            {"title": "A record of every garment", "text": "Every piece we handle is logged with how it was cared for."},
            {"title": "Monthly or yearly", "text": "Pay monthly, or pay for a year and get two months free."},
            {"title": "The right hands for every fabric", "text": "Dry cleaning, repairs and specialist pieces go to partners chosen for that work."},
        ],
        "faq_heading": "Questions",
        "faqs": [
            {"question": "Where does LAVE collect?",
             "answer": "SW11 and Nine Elms for now, on a fixed collection day for each neighbourhood."},
            {"question": "What if I need more than my allowance?",
             "answer": "Members pay £16 for each additional bag and £15 a month for each extra storage box. Dry "
                       "cleaning is charged per item."},
            {"question": "Can I change my plan later?",
             "answer": "Yes. You can move between Essence, Elevate and Éclat from your account."},
            {"question": "How does yearly billing work?",
             "answer": "Pay for twelve months upfront and get two months free."},
        ],
        "prive_heading": "Care for the larger household",
        "prive_text": "An exclusive textile care service for large houses and mansions.",
        "prive_image": WP + "2025/06/LAVE_Monthly-Linen-Refresh_MAISON-PRIVE.webp",
        "closing_heading": "Join as a founding member",
        "closing_text": "Choose a plan today and keep your founding price for as long as you stay.",
        "closing_button": "Choose your membership",
    }


def laveworld() -> dict:
    return {
        "heading": "Welcome to LAVEWorld",
        "lead": "The story, knowledge and community behind LAVE.",
        "text": f"{content.SLOGAN}. {content.TAGLINE}. {content.SERVICE_MESSAGE}.",
        "journal_heading": "THREAD by LAVE",
        "journal_text": "Notes on caring for the textiles in your life.",
        "values_heading": "What guides us",
        "connect": {"eyebrow": "Connect", "heading": "Join LAVEWorld",
                    "text": "Members enjoy monthly care, repairs, storage and invitations to LAVE Experiences across lifestyle and sport.",
                    "button": "See membership", "image": WP + "2025/12/LAVE-Membership.webp"},
    }


def resell() -> dict:
    """Atelier → Rehome → Resell: the banner, the category banners between groups of pieces, and the service strip.
    The pieces themselves are added in /admin → Website → Resell."""
    return {
        "banner": {"image": WP + "2025/11/LAVE-Fabric-Care-Atelier-scaled.webp", "title": "The Resell Edit",
                 "text": "Luxury and rare pieces, new or nearly new, each one cleaned, restored and checked by our "
                         "atelier before it finds its next home."},
        "categories": [
            {"key": "bags", "title": "Bags", "banner_image": "", "banner_label": "Bags"},
            {"key": "ready-to-wear", "title": "Ready-to-wear", "banner_image": WP + "2024/07/LAVE-Atelier-Store-Couture.avif",
             "banner_label": "Ready-to-wear"},
            {"key": "shoes", "title": "Shoes", "banner_image": "", "banner_label": "Shoes"},
            {"key": "accessories", "title": "Accessories", "banner_image": WP + "2025/11/LAVE-Atelier-Store-Textile.webp",
             "banner_label": "Accessories"},
            {"key": "home", "title": "Home textiles", "banner_image": WP + "2024/07/LAVE-Atelier-Store-Furnishings.avif",
             "banner_label": "Home textiles"},
        ],
        "services": [
            {"title": "Private viewing", "text": "See a piece in person at the atelier, by appointment.",
             "href": "/contact/?topic=resell"},
            {"title": "Cared for by LAVE", "text": "Every piece is cleaned, restored and checked before it's offered.",
             "href": "/atelier/"},
            {"title": "Consign with us", "text": "Pass on a piece you no longer wear. We care for it and find it a new home.",
             "href": "/contact/?topic=consign"},
        ],
        "empty_heading": "The first pieces arrive soon",
        "empty_text": "We're preparing our first edit. Have a piece you'd like to rehome? Tell us about it.",
    }


def signup() -> dict:
    """The newsletter box at the bottom left of the site (services/newsletter.py)."""
    return {
        "heading": "The Atelier and Apothecary open soon.",
        "text": "Join the list to hear first, before anything goes on sale.",
        "button": "Join",
        "note": "Occasional emails from LAVE. Unsubscribe at any time.",
        "thanks": "Thank you. Please check your inbox and confirm your email to join the list.",
    }


def experiences() -> dict:
    """The LAVE Experiences page (/memberships/access/upcoming-events/): dated events come from the Journal (kind
    "event"); these are the experiences that run all year, in the words of the membership plans (app/plans.py).
    "groups" lists who each is for, from: households, individuals, corporates (empty: everyone)."""
    return {
        "title": "LAVE Experiences",
        "intro": "Experiences that go beyond the wardrobe, for LAVE members. New dates are added through the year, and "
                 "members hear first.",
        "coming_up": "Coming up",
        "throughout": "Throughout the year",
        "no_dates_text": "No dated experiences are scheduled right now. Members hear first when new ones open.",
        # Under each experience's own page.
        "small_print_text": "If your plans change, please give up your place on this page as early as you can, so someone "
                            "on the waiting list can come. Places are personal to the member who reserves them.",
        "ongoing": [
            {"title": "LAVE Strides", "eyebrow": "Sport", "groups": "", "when": "Monthly",
             "who": "All members: Essence, Elevate and Éclat",
             "text": "Monthly group runs for LAVE members.",
             "image": WP + "2025/12/LAVE-Membership.webp", "link_label": "See membership",
             "link_href": "/memberships/#compare"},
            {"title": "LAVEYoga", "eyebrow": "Wellbeing", "groups": "individuals, households", "when": "Coming soon",
             "who": "Elevate and Éclat members, with family sessions for Éclat",
             "text": "Monthly yoga sessions for members, and family sessions for Éclat members.",
             "image": WP + "2025/05/LAVE_WELLNESS_Fabric_Care.avif", "link_label": "See membership",
             "link_href": "/memberships/#compare"},
            {"title": "Founders Lab", "eyebrow": "Community", "groups": "individuals", "when": "Coming soon",
             "who": "Elevate and Éclat members",
             "text": "Quarterly evenings for founders and professionals.",
             "image": WP + "2025/08/LAVE-Business-Dry-Cleaning-Office-Workers.avif", "link_label": "See membership",
             "link_href": "/memberships/#compare"},
            {"title": "LAVE Family", "eyebrow": "Family", "groups": "households", "when": "Coming soon",
             "who": "Éclat members",
             "text": "City visits for children, such as a tour of Parliament, museums and behind-the-scenes visits to "
                     "London landmarks.",
             "image": WP + "2025/05/LAVE_GIRL_Fabric_Care.avif", "link_label": "See Éclat",
             "link_href": "/memberships/#eclat"},
        ],
    }


def invoices() -> dict:
    """Wording on invoices and their emails (services/documents.py). Terms: 0 (due on receipt), 7, 14 or 30 days."""
    return {
        "terms_days": "14",
        "how_to_pay": "To pay, reply to this email and we'll send you a secure card payment link, or ask us for our "
                      "bank details.",
        "thanks": "Thank you for choosing LAVE.",
    }


# What /admin → Website lists, in order. "locked" lists can't have entries added or removed; "readonly" fields can't change.
DOCUMENTS = {
    "home": {"title": "Home page", "help": "The two halves of the home page.", "default": home},
    "page.atelier": {"title": "Atelier page", "help": "Every heading, paragraph, card and photo on the Atelier page.",
                     "default": atelier, "locked": ["collections"]},
    "page.apothecary": {"title": "Apothecary page", "help": "Introduction, section notes and the waitlist box.",
                        "default": apothecary, "locked": ["groups"]},
    "page.membership": {"title": "Membership page", "help": "Every line on the Membership page: the opening, the recommended plan "
                        "and what each plan is worth, A month with LAVE, Experiences, the promise, questions, LAVE Privé "
                        "and the closing line. Prices and benefits are under Membership plans.",
                        "default": membership},
    "page.laveworld": {"title": "LAVEWorld page", "help": "Introduction and section headings.", "default": laveworld},
    "menus": {"title": "Menus", "help": "The photo columns and links in each dropdown. The four sections and their "
                                         "sub-menus are fixed, because pages and web addresses hang off their names.",
              "default": menus, "locked": ["sections", "subnav"], "readonly": ["key", "path", "sections.title", "subnav.title"]},
    "plans": {"title": "Membership plans", "help": "Tier names, prices and benefits. Stripe follows these prices automatically; current members keep the price they joined at.",
              "default": plans, "locked": ["plans", "values"], "readonly": ["code", "tier"]},
    "page.resell": {"title": "Resell page", "help": "The banner, a photo banner for each category (leave the photo "
                    "empty to show none) and the service strip. Add the pieces under Website → Resell.",
                    "default": resell, "locked": ["categories"], "readonly": ["key"]},
    "footer": {"title": "Footer", "help": "Use **double asterisks** around words to make them bold.", "default": footer,
               "locked": ["social"], "readonly": ["name"]},
    "signup": {"title": "Newsletter box", "help": "The small box at the bottom left that invites visitors to join the "
               "list. \"Thanks\" shows after they sign up. See who has joined under Journal → Newsletter.",
               "default": signup},
    "page.experiences": {"title": "Experiences page", "help": "The LAVE Experiences page. Dated events are written in "
                         "Journal (type: Event) and appear under \"Coming up\" until they end; the list below is the "
                         "experiences that run all year. \"Groups\" says who each is for, for its tab: any of households, "
                         "individuals, corporates, separated by commas (empty: everyone, shown under All).",
                         "default": experiences},
    "invoices": {"title": "Invoices", "help": "Default payment terms (0 for due on receipt, or 7, 14 or 30 days), how "
                 "clients can pay, and the closing line. Add your bank details to \"How to pay\" if you take bank "
                 "transfers. Each invoice keeps the terms it was issued with.", "default": invoices},
}
