from flask import Flask, request, jsonify
from flask_cors import CORS
from anymnc import trust_score_pipeline  # if it's in another file

app = Flask(__name__)
CORS(app)  # Allow frontend (e.g., HTML/JS) to access API

@app.route('/verify', methods=['POST'])
def verify_collaboration():
    data = request.get_json()
    company_a = data.get("company_a")
    company_b = data.get("company_b")

    if not company_a or not company_b:
        return jsonify({"error": "Both company_a and company_b are required"}), 400

    result = trust_score_pipeline(company_a, company_b)
    return jsonify(result)

if __name__ == "__main__":
    app.run(debug=True)
