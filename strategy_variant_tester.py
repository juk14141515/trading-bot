def evaluate(name,win_rate=0,pnl=0,max_drawdown=0):
 score=(float(win_rate)*0.5)+(float(pnl)*0.3)-(float(max_drawdown)*0.2)
 return {'strategy':name,'score':round(score,2),'research_only':True}
