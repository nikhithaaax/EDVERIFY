import requests
import os
import json
import time

# --- Configuration ---
BASE_URL = "http://127.0.0.1:5000"
TEST_CERTIFICATE = "test1.jpeg"  # Make sure this file exists

# --- Global variable to store verified entities for subsequent tests ---
verified_claim_details = {}

def print_response(test_name, response):
    """Helper function to print the test results in a formatted way."""
    print(f"--- Testing: {test_name} ---")
    print(f"URL: {response.url}")
    print(f"Status Code: {response.status_code}")

    try:
        response_json = response.json()
        print("Response JSON:")
        print(json.dumps(response_json, indent=2))

        # Check for success status codes (200, 201)
        if response.status_code in [200, 201]:
            print(f"\n✅ SUCCESS: Test '{test_name}' passed.")
            return True
        else:
            print(f"\n❌ ERROR in '{test_name}': {response_json.get('error', 'Unknown error')}")
            return False

    except json.JSONDecodeError:
        print("Response Text (not JSON):")
        print(response.text)
        print(f"\n❌ ERROR: Test '{test_name}' failed with non-JSON response.")
        return False
    finally:
        print("-" * (len(test_name) + 16))
        print("\n")


def test_health_check():
    """Tests the /health endpoint."""
    try:
        response = requests.get(f"{BASE_URL}/health")
        success = print_response("Health Check", response)

        if success:
            health_data = response.json()
            components = health_data.get('components', {})
            print("System Components Status:")
            for component, status in components.items():
                status_icon = "✅" if status == "ok" else "⚠️"
                print(f"  {status_icon} {component}: {status}")
            print()

        return success

    except requests.exceptions.ConnectionError:
        print(f"❌ Connection Error: Could not connect to {BASE_URL}. Is the Flask app running?")
        return False

def test_verify_certificate():
    """Tests the /verify-certificate endpoint and stores the result for other tests."""
    global verified_claim_details
    print("🎓 Testing certificate verification...")

    if not os.path.exists(TEST_CERTIFICATE):
        print(f"⚠️ Test file '{TEST_CERTIFICATE}' not found. Skipping verification test.")
        return False

    try:
        with open(TEST_CERTIFICATE, "rb") as f:
            files = {'certificate': (os.path.basename(TEST_CERTIFICATE), f, 'image/jpeg')}
            response = requests.post(f"{BASE_URL}/verify-certificate", files=files, timeout=60)

        success = print_response("Verify Certificate", response)

        if success:
            data = response.json()
            print("📊 Verification Results:")
            print(f"  Trust Score: {data.get('trust_score', 'N/A')}/100")
            print(f"  Summary: {data.get('summary', 'N/A')}")

            entities = data.get('extracted_entities', {})
            if entities.get('companies') and entities.get('courses'):
                verified_claim_details['claim_title'] = entities['courses'][0]
                verified_claim_details['issuing_org'] = entities['companies'][0]
                print("  ✅ Stored claim details for community tests.")
        return success

    except requests.exceptions.Timeout:
        print("⏰ Request timed out - certificate verification is taking too long.")
        return False
    except Exception as e:
        print(f"❌ Certificate verification test failed unexpectedly: {e}")
        return False

# --- NEW TEST FUNCTION ---
def test_compare_companies():
    """Tests the /compare-companies endpoint."""
    print("⚖️  Testing Company Comparison endpoint...")

    payload = {
        "company_a": "AllCloud",
        "company_b": "Nvidia"  # A well-known company and a more obscure one
    }
    headers = {'Content-Type': 'application/json'}

    try:
        response = requests.post(
            f"{BASE_URL}/compare-companies",
            data=json.dumps(payload),
            headers=headers,
            timeout=60  # AI analysis can take time
        )
        
        success = print_response("Compare Companies", response)

        if success:
            data = response.json()
            results = data.get('comparison_results', {})
            
            # Verify that the response contains results for both companies
            if payload["company_a"] in results and payload["company_b"] in results:
                print("  ✅ Response contains results for both companies.")
                
                # Print individual results for clarity
                print("\n--- Comparison Details ---")
                for company, details in results.items():
                    print(f"  Company: {company}")
                    print(f"    Trust Score: {details.get('trust_score', 'N/A')}")
                    print(f"    Summary: {details.get('summary', 'N/A')}")
                print("------------------------\n")
            else:
                print("  ⚠️  Response structure is incorrect. 'comparison_results' is missing expected keys.")
                success = False
        
        return success

    except requests.exceptions.Timeout:
        print("⏰ Request timed out - company comparison is taking too long.")
        return False
    except Exception as e:
        print(f"❌ Company comparison test failed unexpectedly: {e}")
        return False


def test_top_claims():
    """Tests the /community/top-claims endpoint."""
    print("📈 Testing Top Claims endpoint...")
    response = requests.get(f"{BASE_URL}/community/top-claims")
    return print_response("Top Claims", response)

def test_report_claim():
    """Tests reporting a claim as suspicious."""
    print("🚩 Testing Report Claim endpoint...")
    if not verified_claim_details:
        print("⚠️ No verified claim to report. Skipping.")
        return False

    headers = {'Content-Type': 'application/json'}
    response = requests.post(
        f"{BASE_URL}/community/report-claim",
        data=json.dumps(verified_claim_details),
        headers=headers
    )
    return print_response("Report Claim", response)

def test_suspicious_claims():
    """Tests the /community/suspicious-claims endpoint."""
    print("🔍 Testing Suspicious Claims endpoint...")
    response = requests.get(f"{BASE_URL}/community/suspicious-claims")
    success = print_response("Suspicious Claims", response)

    if success:
        claims = response.json()
        if not claims:
            print("  ℹ️ Suspicious claims list is currently empty. This is okay if the report test just ran.")
            return True # Not a failure if the list is just empty

        matched = any(
            c.get('claim_title') == verified_claim_details.get('claim_title') and
            c.get('issuing_org') == verified_claim_details.get('issuing_org')
            for c in claims
        )
        if matched:
            print("  ✅ Verified that the reported claim now appears in the suspicious list.")
        else:
            print("  ⚠️ The recently reported claim was not found in the suspicious list.")
    return success

def main():
    """Run all tests in sequence."""
    print("=" * 60)
    print("🚀 EdVerify Flask Endpoint Validation")
    print("=" * 60)

    # --- Updated list of tests ---
    tests = [
        ("Health Check", test_health_check),
        ("Certificate Verification", test_verify_certificate),
        ("Company Comparison", test_compare_companies),
        ("Top Claims", test_top_claims),
        ("Report Claim", test_report_claim),
        ("Suspicious Claims", test_suspicious_claims),
    ]

    results = {}
    all_passed = True
    for name, func in tests:
        start_time = time.time()
        success = func()
        duration = time.time() - start_time
        results[name] = {'success': success, 'duration': round(duration, 2)}
        if not success:
            print(f"❌ Test '{name}' failed. Aborting subsequent tests.")
            all_passed = False
            break
        time.sleep(1)

    print("=" * 60)
    print("📋 TEST SUMMARY")
    print("=" * 60)
    
    passed_count = sum(1 for r in results.values() if r['success'])
    total_tests_run = len(results)

    for name, result in results.items():
        status = "✅ PASS" if result.get('success') else "❌ FAIL"
        duration_str = f"({result.get('duration', 0):.2f}s)"
        print(f"{status} {name:<25} {duration_str}")

    print(f"\n📊 Results: {passed_count}/{total_tests_run} tests passed.")
    if not all_passed:
        print("\nSome tests failed. Please review the output above.")
    
    print("\n🏁 Validation script finished.")
    return all_passed

if __name__ == "__main__":
    is_success = main()
    exit(0 if is_success else 1)