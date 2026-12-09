"""Predeclared choice between two delivery-only candidates. No model or product imports."""
def choose_arm(*, val_clean, retained, short_noninferior, atoms_noninferior, focus_atoms_gain, focus_source_gain):
    reasons=[]
    if not val_clean:reasons.append("验证集有退步")
    if not retained:reasons.append("已答对题交付卡缩小")
    if not short_noninferior:reasons.append("短参考命中退步")
    if not atoms_noninferior:reasons.append("答案原子完整率退步")
    if focus_atoms_gain<=0 and focus_source_gain<=1e-12:reasons.append("重点失分组相对纯减税没有净增")
    return ("ArmA" if reasons else "ArmB"),reasons

