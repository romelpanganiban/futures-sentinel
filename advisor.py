"""Optional model veto. A model cannot set size, price, leverage or send orders."""
import json, os
from urllib.request import Request,urlopen

def make_review():
    if os.getenv("AI_REVIEW","off").lower()!="on":return None
    key=os.getenv("OPENAI_API_KEY","");model=os.getenv("OPENAI_MODEL","")
    if not key or not model:raise RuntimeError("AI_REVIEW on requires a local API key and model.")
    def review(features):
        payload={"model":model,"input":"You review an educational paper-futures signal. Return exactly ALLOW or VETO. Veto if indicators are inconsistent or context is insufficient. Do not suggest trades or change any prices, sizes, or limits. Numeric features: "+json.dumps(features),"max_output_tokens":64,"store":False}
        try:
            req=Request("https://api.openai.com/v1/responses",data=json.dumps(payload).encode(),
              headers={"Authorization":"Bearer "+key,"Content-Type":"application/json"},method="POST")
            with urlopen(req,timeout=12) as res: result=json.load(res)
            output="".join(item.get("text","") for message in result.get("output",[])
                if message.get("type")=="message" for item in message.get("content",[]) if item.get("type")=="output_text")
            return result.get("status")=="completed" and output.strip()=="ALLOW"
        except Exception:
            return False
    return review
