# Gate 1 · Fuss–Catalan comparison for degree three

For \(d=3\), \(0<s\le5\), \(t>s\), \(0<p<1/3\), and integer \(b\ge0\), the shifted order \(N_t-b\le_{\rm st}N_s\) holds exactly when \(L_3\le1\), where \(L_d\) is the limiting mass ratio below. The same threshold gives the optimal bounded displacement. All shape parameters in this statement are real.

## Normalization, recurrence, and limit

For integer \(d\ge2\) and \(0<p<1/d\), use the normalization
\[
\alpha=1-p,\qquad r=p\alpha^{d-1},\qquad
\rho_d=\frac{(d-1)^{d-1}}{d^d},\qquad \tau_d=\frac d{d-1}.
\]
The map \(p\mapsto p(1-p)^{d-1}\) increases from \(0\) to \(\rho_d\) on this interval because its derivative is \((1-p)^{d-2}(1-dp)>0\). The branch of \(C_d=1+zC_d^d\) issuing from \(C_d(0)=1\) therefore has \(C_d(r)=1/\alpha\). [Supplied note, Appendix A.1](docs/catalan_transport_note.pdf#page=10).

Lagrange inversion applied to \(C_d-1=z(1+(C_d-1))^d\), with outer function \((1+w)^u\), gives constant term \(1\) and, for \(u>0\) and \(k\ge1\),
\[
[z^k]C_d(z)^u=\frac{u}{k}[w^{k-1}](1+w)^{dk+u-1}
 =A_{d,u}(k)=\frac{u\Gamma(dk+u)}
 {\Gamma(k+1)\Gamma((d-1)k+u+1)}.
\]
These coefficients are positive, and the same gamma formula gives \(A_{d,u}(0)=1\). For fixed \(a>0,c\), Stirling's formula gives \(\Gamma(ak+c)\sim \sqrt{2\pi}\,e^{-ak}(ak)^{ak+c-1/2}\). In the quotient, the exponential bases contribute \(d^{dk}/(d-1)^{(d-1)k}=\rho_d^{-k}\), and the powers of \(k\) give \(k^{-3/2}\). The remaining constants yield
\[
A_{d,u}(k)\sim\frac{u\tau_d^u}{\sqrt{2\pi d(d-1)}}\,\rho_d^{-k}k^{-3/2}.
\]
The series thus converges at \(r<\rho_d\), where it sums to \(C_d(r)^u\) by continuation along the branch. Hence \(f_u(k)=\Pr(N_u=k)=\alpha^u A_{d,u}(k)r^k\) is a probability mass with generating function \([C_d(rz)/C_d(r)]^u\). Multiplying these generating functions adds the shapes. In particular, adding an independent nonnegative \(N_{t-s}\) to \(N_s\) gives the law of \(N_t\) and proves \(N_s\le_{\rm st}N_t\).

The gamma recurrence gives \(A_{d,u}(k+1)/A_{d,u}(k)=M_u(k)=P_u(k)/Q_u(k)\), with
\[
P_u(x)=\prod_{j=0}^{d-1}(dx+u+j),\qquad
Q_u(x)=(x+1)\prod_{j=1}^{d-1}((d-1)x+u+j).
\]
Both products are positive for \(x\ge0\). Define \(h_k=A_{d,t}(k+b)/A_{d,s}(k)\) and \(R_k=f_t(k+b)/f_s(k)=\alpha^{t-s}r^b h_k\). Then \(R_{k+1}/R_k=h_{k+1}/h_k=M_t(k+b)/M_s(k)\). Its comparison with \(1\) has the sign of
\[
D(x)=P_t(x+b)Q_s(x)-Q_t(x+b)P_s(x)
\]
at \(x=k\). The coefficient asymptotic gives \(R_k\to L_d=(t/s)H^{t-s}q^b\), where \(H=\alpha\tau_d>1\) and \(q=r/\rho_d\in(0,1)\). If \(L_d>1\), every sufficiently large \(k\) has \(f_t(k+b)>f_s(k)\). Summing those positive mass differences over the tail proves failure of the shifted order for any \(d\ge2\).

## The leading term of the shifted difference

Divide \(P_u\) and \(Q_u\) by their leading constants \(d^d\) and \((d-1)^{d-1}\). The offsets in the resulting monic factors are
\[
a_j=(u+j)/d\quad(0\le j<d),\qquad
v_0=1,\quad v_j=(u+j)/(d-1)\quad(1\le j<d).
\]
Write \(A=\sum a_j=u+(d-1)/2\) and \(V=\sum v_j=1+u+d/2\). The second coefficient below the leading term of a monic product with offsets \(w_j\) is \(((\sum w_j)^2-\sum w_j^2)/2\). Dividing the two monic products gives
\[
\rho_d M_u(x)=1-\frac{3}{2x}+\frac{C(u)}{x^2}+O(x^{-3}),
\qquad
C(u)=\frac{(A-V)^2+\sum v_j^2-\sum a_j^2}{2}.
\]
The \(u\)-dependent terms of \(\sum a_j^2\) are \(u^2/d+(d-1)u/d\), and those of \(\sum v_j^2\) are \(u^2/(d-1)+du/(d-1)\). Consequently \(C(u)=[u^2+(2d-1)u]/[2d(d-1)]\) plus a constant depending only on \(d\). Replacing \(x\) by \(x+b\) adds \(3b/2\) to the \(x^{-2}\) coefficient. The constant and \(x^{-1}\) terms in \(M_t(x+b)-M_s(x)\) cancel. Since \(D(x)=Q_t(x+b)Q_s(x)[M_t(x+b)-M_s(x)]\), its raw coefficients at degrees \(2d\) and \(2d-1\) vanish. The coefficient at degree \(2d-2\) is
\[
d^d(d-1)^{d-1}\left[\frac{3b}{2}
+\frac{(t-s)(t+s+2d-1)}{2d(d-1)}\right]>0.
\]
This proves the degree and leading coefficient in blueprint (10) for every \(d\ge2,\ t>s>0,\ b\ge0\), including \(b=0\).

## Shape and index signs for \(d=3\)

For real \(x\ge0\) let \(B=(2x+u+1)(2x+u+2)\), so \(Q_u=(x+1)B\). The quotient rule gives \(\partial_u M_u(x)=J(x,u)/[(x+1)B^2]\), with \(J=(\partial_uP_u)B-P_u(\partial_uB)\). Expanding the factor products gives blueprint (12):
\[
\begin{aligned}
J(x,u)={}&(u+1)^2(u+2)^2
+(30+60u+39u^2+8u^3)x\\
&+(65+78u+21u^2)x^2+(45+18u)x^3.
\end{aligned}
\]
The strictly positive constant term and the positive remaining coefficients for \(u>0\) show that \(M_u(x)\) strictly increases with \(u\).

The numerator \(P_s(x+1)Q_s(x)-Q_s(x+1)P_s(x)\) of the index step is \(\sum_{i=0}^4c_i(s)x^i\), with coefficients in blueprint (13):
\[
\begin{aligned}
c_4&=162,\\
c_3&=708+234s-18s^2,\\
c_2&=1056+771s+72s^2-21s^3,\\
c_1&=618+767s+230s^2-11s^3-8s^4,\\
c_0&=(s+1)(s+2)(s+3)(s+4)(5-s).
\end{aligned}
\]
For \(0<s\le5\), use \(s^2\le5s,\ s^3\le5s^2,\ s^4\le25s^2\) to obtain
\[
\begin{aligned}
c_3&\ge708+(234-90)s=708+144s,\\
c_2&\ge1056+771s-33s^2\ge1056+606s,\\
c_1&\ge618+767s-25s^2\ge618+642s.
\end{aligned}
\]
Also \(c_0\ge0\). At \(s=5\), \(c_0(5)=0\), so \(M_5(1)=M_5(0)\) and all later integer steps are strict. Since both recurrence denominators in the index step are positive, \(M_s(k+b)\ge M_s(k)\) for every integer \(k,b\ge0\). Shape monotonicity now gives
\[
\frac{R_{k+1}}{R_k}=\frac{M_t(k+b)}{M_s(k)}>
\frac{M_s(k+b)}{M_s(k)}\ge1.
\]
The ratios increase to \(L_3\). When \(L_3\le1\) this gives \(f_t(k+b)\le f_s(k)\) at each \(k\ge0\). Summing from any nonnegative integer threshold gives the required tail inequality, including at \(L_3=1\). Negative integer thresholds are automatic because \(N_s\ge0\), and integer thresholds determine the order of integer-valued laws.

The endpoint five is sharp for uniform increase of the ratio. At \(b=1\), direct cancellation of the recurrence factors gives \(M_t(1)=(t+5)/2\) and \(M_s(0)=s\). Thus \(h_1/h_0<1\) whenever \(s>5\) and \(0<t-s<s-5\). For \(s=6,\ t=13/2\) the step is \(23/24\). This example tests the initial ratio step. The general stochastic-order criterion outside the proved subdomain remains open in this derivation.

## Optimal bounded displacement

Let \(\mathcal Q_s,\mathcal Q_t\) be the quantile functions of the two laws. For a common \(U\) uniform on \((0,1)\), the two stochastic orders \(N_t-b\le_{\rm st}N_s\le_{\rm st}N_t\) imply \(0\le\mathcal Q_t(U)-\mathcal Q_s(U)\le b\). Conversely, any coupling with \(|N_t-N_s|\le b\) almost surely has \(N_t-b\le N_s\) almost surely and gives the shifted order. Displacements are integers, so a bound strictly below integer \(b\) would also imply a bound of \(b-1\). Therefore the least tail-admissible shift in the proved subdomain equals the exact \(W_\infty\) distance
\[
b_{\rm tail}=\min\{b\in\mathbb Z_{\ge0}:L_3\le1\}
=\left\lceil\frac{\log(t/s)+(t-s)\log H}{-\log q}\right\rceil .
\]

## Exact rational decisions beyond the continuum proof

For rational inputs and \(t-s=a/m\) in lowest terms, \(L_d\le1\) is equivalent to \((t/s)^m H^a q^{bm}\le1\). Each base is a positive rational. Comparing integer cross-products handles equality exactly. The expression strictly decreases in \(b\), starting above \(1\) and converging to \(0\), so exponential bracketing and integer bisection find the first admissible shift with exact comparisons.

With positive leading coefficient, zero coefficient sign variations make \(D(x)\) nonnegative for \(x\ge0\). One variation gives exactly one positive root counted with multiplicity by Descartes' rule. The sign is negative before that root and positive after it on \((0,\infty)\). A zero at the origin leaves the initial ratio step unchanged. Thus \(R_k\) first weakly decreases and then weakly increases to \(L_d\le1\), with either part allowed to be empty. The shifted mass differences \(e_k=\Pr(N_t=k+b)-\Pr(N_s=k)\) can be positive only in an initial segment. Their tail sum starts at \(T_0=\Pr(N_t\ge b)-1\le0\) and weakly decreases while \(e_k>0\), since \(T_{k+1}=T_k-e_k\). Every later tail sums nonpositive terms, so \(T_k\le0\) for all \(k\), including when \(L_d=1\).

Suppose this tail test passes, and write \(D(x)=\sum_{i=0}^n a_i x^i\), with \(a_n>0\) as proved above. Doubling a positive integer \(K\) eventually gives \(a_nK^n>\sum_{a_i<0}|a_i|K^i\), since all negative terms have lower degree. For every \(x\ge K\), each \(x^{i-n}\) in that sum is bounded above by \(K^{i-n}\). Dropping nonnegative lower terms thus proves \(D(x)/x^n>0\) throughout the suffix. Hence \(R_k\) increases to \(L_d\le1\) for \(k\ge K\), which certifies every tail starting at or above \(K\).

For the remaining thresholds \(1\le k<K\), the tail inequality is equivalent to \(\Pr(N_t<k+b)\ge\Pr(N_s<k)\). With the rational prefix \(U_u(j)=\sum_{i=0}^{j-1}A_{d,u}(i)r^i\), this is exactly
\[
\alpha^{t-s}U_t(k+b)\ge U_s(k)
\quad\Longleftrightarrow\quad
\alpha^a U_t(k+b)^m\ge U_s(k)^m .
\]
The equivalence uses monotonicity of the \(m\)-th power on nonnegative values. The terms of each prefix start at \(1\) and advance by the rational factor \(rP_u(i)/Q_u(i)\). A failed comparison gives a finite violating threshold. If all pass, they cover every threshold outside the suffix except \(k=0\) and the negative thresholds, which hold automatically. The bound proves termination in exact arithmetic, while a capped computation that stops before checking the prefix remains unresolved.

## Symbolic replay

Run `.venv/bin/python -m fuss_cert derive --out results/derivations` to expand the recurrence factors with integer and rational arithmetic. The command stores the full coefficient tables, coefficientwise residuals for (12) and (13), both canceled terms and the raw leading term for the degree fixtures, and the adverse ratio step in `results/derivations/coefficients.json`. The symbolic table rows are in ascending index powers, and their entries are in ascending shape powers. The rational fixtures check the general leading-term formula at the recorded inputs. The offset expansion above proves the formula for arbitrary degree.
