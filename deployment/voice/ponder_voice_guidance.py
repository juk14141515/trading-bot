"""Fixed, read-only explanations for the guided Ponder voice trial."""
import re
from xml.etree.ElementTree import Element, SubElement, tostring


INCIDENTS = {
    'live_engine_down': (
        'The live trading engine service is down.',
        'Check the live service and its latest error on the Ponder System page. Review broker orders and positions separately.',
    ),
    'live_engine_stalled': (
        'Ponder stopped receiving fresh health updates from the live engine.',
        'Check the engine heartbeat and broker connectivity. Verify the last account observation before relying on dashboard numbers.',
    ),
    'unprotected_live_position': (
        'The engine reported a live position without verified stop coverage.',
        'Check the position and its open protective orders directly with your broker. Compare the covered quantity with the position.',
    ),
}


def explanation(incident, speech='', latest_status='unknown'):
    summary, first_check = INCIDENTS[incident]
    words = set(re.findall('[a-z]+', speech[:256].lower()))
    if words & {'online', 'recovered', 'back', 'resolved'}:
        if latest_status == 'healthy':
            return 'The latest health check is healthy. Review the incident in Ponder for details.'
        if latest_status in INCIDENTS:
            return INCIDENTS[latest_status][0] + ' Check Ponder before taking action.'
        return 'I cannot confirm recovery from a fresh health check. Open Ponder to review.'
    if words & {'fix', 'check', 'first', 'repair', 'next'}:
        return first_check
    if words & {'wrong', 'happened', 'why', 'problem', 'incident'}:
        return summary
    return 'Try asking what happened, what to check first, or whether the system recovered.'


def spoken_test():
    document = Element('Response')
    SubElement(document, 'Say', voice='Polly.Joanna', language='en-US').text = (
        'This is a Ponder voice test. There is no active incident. '
        'Here is an example. ' + INCIDENTS['live_engine_stalled'][0] + ' '
        + INCIDENTS['live_engine_stalled'][1]
    )
    SubElement(document, 'Hangup')
    return tostring(document, encoding='unicode')
