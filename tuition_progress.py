"""Display actual recorded payments, without percentage estimates or pending claims."""
def payment_percent(billed, paid):
    if billed <= 0:
        return None
    # Truncate at a tenth to avoid displaying 100% before fully paid.
    return min(1000,max(0,(paid*1000)//billed))/10

def summarize(learners, bills):
    """Only pass a caller's role-authorized learners and bills."""
    totals={l.id:{"learner":l.full_name,"billed":0,"paid":0,"count":0} for l in learners}
    for b in bills:
        if b.learner_id not in totals:
            continue
        row=totals[b.learner_id]
        row["billed"]+=b.amount
        row["paid"]+=b.paid
        row["count"]+=1
    for row in totals.values():
        row["balance"]=max(0,row["billed"]-row["paid"])
        row["percent"]=payment_percent(row["billed"],row["paid"])
    return list(totals.values())
