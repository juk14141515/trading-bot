SECTOR_MEMORY={}

def update_sector(symbol,sector,score):
    sector=str(sector or 'UNKNOWN').upper()

    if sector not in SECTOR_MEMORY:
        SECTOR_MEMORY[sector]=[]

    SECTOR_MEMORY[sector].append(float(score))

    SECTOR_MEMORY[sector]=SECTOR_MEMORY[sector][-50:]


def get_sector_strength(sector):
    sector=str(sector or 'UNKNOWN').upper()

    values=SECTOR_MEMORY.get(sector,[])

    if not values:
        return {'sector':sector,'strength':50,'research_only':True}

    avg=sum(values)/len(values)

    return {
      'sector':sector,
      'strength':round(avg,2),
      'samples':len(values),
      'research_only':True
    }
