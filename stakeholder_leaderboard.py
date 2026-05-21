def rank(symbol_payloads):
 ranked=[]

 for payload in symbol_payloads:
   ranked.append({
    'symbol':payload.get('symbol'),
    'score':payload.get('stakeholder_score',0)
   })

 ranked.sort(key=lambda x:x['score'],reverse=True)

 return {
  'leaderboard':ranked[:25],
  'research_only':True
 }
