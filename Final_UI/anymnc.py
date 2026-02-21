#
# PROTOTYPE FOR DYNAMICALLY VERIFYING GENERAL COMPANY COLLABORATIONS (V3)
#

import requests
from bs4 import BeautifulSoup
from serpapi import GoogleSearch
import json
import time
import re
from urllib.parse import urlparse

# --- API KEY (Ensure this is correct) ---
SERPAPI_KEY = "1f78dd9bbcf229e5bc23504bb41f18a1c0b8cc1f9b34f58bf08f4807d2080d57" # Replace with your SerpAPI key

# --- UTILITY FUNCTIONS ---

def serp_search(query, num_results=3):
    """Performs a Google search using SerpApi and returns a list of links."""
    params = {"engine": "google", "q": query, "api_key": SERPAPI_KEY, "num": num_results}
    search = GoogleSearch(params)
    results = search.get_dict()
    return [result.get("link") for result in results.get("organic_results", [])[:num_results]]

def get_official_domain(company_name):
    """Dynamically finds the official domain of a company using a search query."""
    print(f"INFO: Finding official domain for '{company_name}'...")
    try:
        # A search query likely to return the official site as the first result
        query = f"{company_name} official website"
        links = serp_search(query, 1)
        if links and links[0]:
            # Extract the 'netloc' part (e.g., 'www.coursera.org') from the URL
            domain = urlparse(links[0]).netloc.replace('www.', '')
            print(f"SUCCESS: Found domain '{domain}' for '{company_name}'.")
            return domain
    except Exception as e:
        print(f"ERROR: Could not automatically find domain for '{company_name}': {e}")
    # Fallback for simple names
    return company_name.lower().replace(' ', '') + ".com"

# --- GENERIC VERIFICATION MODULES ---

def check_company_website(company_a, company_b, domain_a):
    """Checks Company A's website for claims of partnership with Company B."""
    print(f"INFO: Checking '{domain_a}' for partnership claims about '{company_b}'...")
    query = f'site:{domain_a} "{company_b}" partner OR collaboration OR alliance'
    keywords = ["proud partner of", "collaboration with", "official partner", "strategic alliance with", "in partnership with"]
    
    try:
        for url in serp_search(query, 2):
            if not url: continue
            res = requests.get(url, timeout=7, headers={'User-Agent': 'Mozilla/5.0'})
            soup = BeautifulSoup(res.text, 'html.parser')
            text = soup.get_text().lower()
            for keyword in keywords:
                if keyword in text and company_b.lower() in text:
                    print(f"SUCCESS: Found partnership claim on {company_a}'s website: {url}")
                    # A claim on an official website is strong evidence.
                    return 90, url
    except Exception as e:
        print(f"ERROR checking {company_a}'s website: {e}")
    return 0, None

def check_news_for_collab(company_a, company_b):
    """Checks news articles for mentions of a collaboration between two companies."""
    print(f"INFO: Checking news for '{company_a}' and '{company_b}' partnership...")
    query = f'"{company_a}" AND "{company_b}" partnership OR collaboration OR joint venture'
    partnership_keywords = ["partner", "partnership", "collaboration", "agreement", "collaborate", "jointly", "alliance", "teams up with"]
    try:
        for url in serp_search(query, 3):
            if not url: continue
            res = requests.get(url, timeout=7, headers={'User-Agent': 'Mozilla/5.0'})
            soup = BeautifulSoup(res.text, 'html.parser')
            text = soup.get_text().lower()
            # Check if both company names and a keyword appear in close proximity
            if all(name.lower() in text for name in [company_a, company_b]) and any(kw in text for kw in partnership_keywords):
                 print(f"SUCCESS: Found relevant news article at {url}")
                 # Third-party news is very strong corroboration.
                 return 85, url
    except Exception as e:
        print(f"ERROR in check_news_for_collab: {e}")
    return 0, None

def crawl_linkedin(company_a, company_b):
    """Checks LinkedIn for partnership claims between two companies."""
    print(f"INFO: Checking LinkedIn for claims about '{company_a}' and '{company_b}'...")
    query = f'site:linkedin.com "{company_a}" "{company_b}" partner'
    try:
        for url in serp_search(query, 2):
            if not url: continue
            res = requests.get(url, timeout=7, headers={'User-Agent': 'Mozilla/5.0'})
            soup = BeautifulSoup(res.text, 'html.parser')
            text = soup.get_text().lower()
            if all(name.lower() in text for name in [company_a, company_b]):
                print(f"SUCCESS: Found partnership claim on LinkedIn: {url}")
                # Social media claims are considered weaker evidence.
                return 40, url
    except Exception as e:
        print(f"ERROR checking LinkedIn: {e}")
    return 0, None

# --- MAIN PIPELINE (NOW FULLY GENERALIZED) ---

def trust_score_pipeline(company_a, company_b):
    """
    Runs all checks for any two companies and returns a score based on the best evidence.
    """
    evidence = []
    
    # Dynamically find the official domains for both companies
    domain_a = get_official_domain(company_a)
    domain_b = get_official_domain(company_b)

    # 1. Check Company A's website for mentions of Company B
    score, url = check_company_website(company_a, company_b, domain_a)
    if score > 0:
        evidence.append({'score': score, 'type': f'claim_by_{company_a}', 'source': url})

    # 2. Check Company B's website for mentions of Company A (Cross-reference)
    score, url = check_company_website(company_b, company_a, domain_b)
    if score > 0:
        evidence.append({'score': score, 'type': f'claim_by_{company_b}', 'source': url})

    # 3. Check third-party news for collaboration
    score, url = check_news_for_collab(company_a, company_b)
    if score > 0:
        evidence.append({'score': score, 'type': 'news_article', 'source': url})
        
    # 4. Check LinkedIn
    score, url = crawl_linkedin(company_a, company_b)
    if score > 0:
        evidence.append({'score': score, 'type': 'linkedin_claim', 'source': url})

    # --- Process the collected evidence ---
    if not evidence:
        final_score = 0
        verdict = "⚠️ Unverified or Insufficient Evidence"
        sources = {}
    else:
        best_evidence = max(evidence, key=lambda x: x['score'])
        final_score = best_evidence['score']
        sources = {item['type']: item['source'] for item in evidence}
        
        # Determine the verdict based on the best score found
        if final_score >= 90:
            verdict = "✅ High Confidence (Claim on Official Website)"
        elif final_score >= 85:
            verdict = "✅ Strong Evidence (Corroborated by News Articles)"
        elif final_score >= 40:
            verdict = "➡️ Some Evidence (Social Media Claim)"

    result = {
        "companies_checked": [company_a, company_b],
        "trust_score": final_score,
        "verdict": verdict,
        "sources": sources
    }
    return result

# --- INTERACTIVE INPUT LOOP ---
if __name__ == "__main__":
    # Required libraries:
    # pip install requests beautifulsoup4 google-search-results fuzzywuzzy
    
    while True:
        print("\n" + "="*50)
        company_a_input = input("Enter Company A's name (or type 'exit' to quit): ")
        if company_a_input.lower() == 'exit':
            break
            
        company_b_input = input(f"Enter Company B's name to check against '{company_a_input}': ")
        if company_b_input.lower() == 'exit':
            break

        print(f"\n--- Verifying: {company_a_input} and {company_b_input} ---")
        final_result = trust_score_pipeline(company_a_input, company_b_input)
        print("\n--- FINAL RESULT ---")
        print(json.dumps(final_result, indent=4))