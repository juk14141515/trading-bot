"""Bounded phone dialogue; fixed explanations remain available with every model offline."""
from xml.etree.ElementTree import Element,SubElement,tostring

EXPLANATIONS={
 'live_engine_down':('The live trading engine service is down.','Check the live dashboard and the service error. Verify broker positions and protective orders separately.'),
 'live_engine_stalled':('The live engine stopped publishing fresh health updates.','Check the heartbeat and broker connectivity. Verify positions and protective orders directly with the broker.'),
 'unprotected_live_position':('The engine reported a position without verified protection.','Check the position and its protective orders directly with your broker. Compare the covered quantity with the position.'),
 'manual_test':('This is a Ponder conversation test. There is no test incident.','You can ask a follow-up question. This call cannot place trades or change settings.')}


def document(text,callback=None,turn=0,wait=None):
    root=Element('Response')
    if wait:
        SubElement(root,'Pause',length='2')
        SubElement(root,'Redirect',method='POST').text=wait
    elif callback and turn<5:
        gather=SubElement(root,'Gather',input='speech dtmf',timeout='6',speechTimeout='2',numDigits='1',language='en-US',action=callback+'?turn='+str(turn),method='POST')
        SubElement(gather,'Say').text=text[:1800]
        SubElement(root,'Say').text='No response heard. Open Ponder when you are ready. Goodbye.'
        SubElement(root,'Hangup')
    else:
        SubElement(root,'Say').text=text[:1800]
        SubElement(root,'Hangup')
    return tostring(root,encoding='unicode')


def fallback(incident,speech,context):
    summary,next_step=EXPLANATIONS.get(incident,('An incident needs your review.','Open Ponder to verify its current status.'))
    words=speech.lower()
    if any(word in words for word in ('recovered','running','resolved','back online')):
        return context.get('engine_summary','Fresh engine visibility is unavailable')+'. This is an observation, not a guarantee the incident is resolved.'
    if any(word in words for word in ('next','fix','check','do first')):return next_step
    return summary+' '+next_step+' The conversational model is not connected right now, so I am using the incident explanation.'
